# pdf_viewer/page_renderer.py — Rendu d'une page PDF en PNG haute résolution (cache disque)
from __future__ import annotations

import hashlib
import logging
import math
import os
import uuid
from pathlib import Path

from config import settings
from config.settings import ASSETS_DIR
from pdf_viewer import engine

logger = logging.getLogger("pdf_viewer.renderer")

_CACHE_SUBDIR = "page_cache"

# Zoom de la vignette (page 1) affichée sur la page Bibliothèque du front.
# Doit rester aligné avec le front (Home.tsx : pageImageUrl(id, 1, 0.5)).
THUMBNAIL_ZOOM = 0.5


def _thumbnail_name() -> str:
    return f"page_{1:03d}_z{THUMBNAIL_ZOOM:g}.png"


def _pdf_hash(pdf_path: str) -> str:
    resolved = str(Path(pdf_path).resolve())
    return hashlib.sha1(resolved.encode("utf-8", errors="ignore")).hexdigest()[:8]


def page_cache_dir(pdf_path: str) -> Path:
    return Path(ASSETS_DIR) / _CACHE_SUBDIR / _pdf_hash(pdf_path)


def _cache_file(cache_dir: Path, name: str) -> Path:
    """`cache_dir / name`, qui ne sort jamais de `cache_dir`.

    Le nom d'une page n'est fait que de nombres venus de la requête (page,
    zoom) : il ne peut contenir ni séparateur ni `..`. La vérification le
    garantit quel que soit l'appelant, sous la forme que CodeQL reconnaît
    (py/path-injection) : `normpath`, puis `startswith` sur le dossier.
    """
    root = os.path.normpath(cache_dir)
    path = os.path.normpath(os.path.join(root, name))
    if not path.startswith(root + os.sep):
        raise ValueError(f"Fichier de cache hors de son dossier : {name!r}")
    return Path(path)


def bounded_scale(width_pt: float, height_pt: float, zoom: float) -> float:
    """L'échelle de rendu : `zoom`, abaissé si la page en sortirait plus grande
    que `PDF_RENDER_MAX_PIXELS`.

    La taille d'une page vient de l'auteur du PDF, et PDFium ne la plafonne
    pas : une page de 200 000 points à la vignette (0,5) demandait un bitmap
    de 10 milliards de pixels, alloué avant toute vérification. Au-delà du
    budget, l'image est moins fine, jamais refusée : le lecteur l'étire à la
    taille de la page."""
    width, height = abs(float(width_pt or 0.0)), abs(float(height_pt or 0.0))
    if not (math.isfinite(width) and math.isfinite(height)) or width <= 0 or height <= 0:
        return zoom
    budget = float(settings.PDF_RENDER_MAX_PIXELS)

    def fits(scale: float) -> bool:
        # Comme pypdfium2 : chaque côté arrondi à l'entier supérieur.
        return math.ceil(width * scale) * math.ceil(height * scale) <= budget

    if fits(zoom):
        return zoom
    # Une page très étirée garde au moins un pixel de large : le côté court
    # arrondi à 1 fait dépasser l'échelle « juste », qu'on resserre alors.
    scale = min(zoom, math.sqrt(budget / (width * height)))
    for _ in range(64):
        if fits(scale):
            return scale
        scale *= 0.9
    return min(scale, 1.0 / max(width, height))


def render_page(pdf_path: str, page_number: int, zoom: float = 2.5, *, skip_if_slow: bool = False) -> str:
    """Rend la page (1-based) en PNG et renvoie le chemin du fichier.

    Réutilise le cache disque si le PNG existe déjà
    (``assets/page_cache/<pdf_hash>/page_NNN_z<zoom>.png``).

    `skip_if_slow` : un rendu que personne n'a demandé (vignette de la
    bibliothèque, image jointe au modèle) n'est pas lancé pour un document
    marqué lent (`slow_marks`) : `SlowDocument`. `engine.PdfiumBusy` si le
    verrou moteur n'a pas pu être pris à temps.
    """
    cache_dir = page_cache_dir(pdf_path)
    cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    out_path = _cache_file(cache_dir, f"page_{page_number:03d}_z{zoom:g}.png")
    if out_path.exists():
        return str(out_path)
    if skip_if_slow:
        from pdf_viewer import slow_marks

        if slow_marks.is_marked(pdf_path):
            raise slow_marks.SlowDocument(pdf_path)

    import pypdfium2 as pdfium

    # PDFium n'est pas thread-safe et le lecteur demande plusieurs pages en
    # parallèle : le RENDU passe par le verrou moteur (voir pdf_viewer/engine.py).
    # L'image en sort copiée (`convert`), indépendante du bitmap de PDFium, qui
    # est refermé sous le verrou lui aussi. La taille de la page est lue sans
    # la charger, avant de dimensionner le bitmap (`bounded_scale`).
    engine.acquire(pdf_path)
    try:
        doc = pdfium.PdfDocument(pdf_path)
        try:
            if page_number < 1 or page_number > len(doc):
                raise ValueError(f"Page {page_number} hors limites (1..{len(doc)})")
            scale = bounded_scale(*doc.get_page_size(page_number - 1), zoom)
            page = doc[page_number - 1]
            try:
                bitmap = page.render(scale=scale)
                try:
                    image = bitmap.to_pil().convert("RGB")
                finally:
                    bitmap.close()
            finally:
                page.close()
        finally:
            doc.close()
    finally:
        engine.release()
    # L'encodage PNG se fait HORS du verrou. C'est l'essentiel du coût d'une
    # page (13 ms contre 2 ms de rendu, mesurés sur un livre de 615 pages), et
    # Pillow relâche le GIL pendant la compression : des pages demandées ensemble
    # s'encodent en parallèle au lieu d'attendre leur tour. Niveau 1 : 30 % plus
    # rapide que le défaut, pour des fichiers 20 % plus gros, servis en local et
    # purgés en fin de séance. Le fichier est écrit à côté puis renommé : une
    # requête concurrente sur la même page ne sert jamais un PNG à moitié écrit.
    # Le nom provisoire suit le motif `page_*.png`, que les purges balaient.
    # Créé en 0600 : une page rendue montre le document de l'élève (B3).
    partial = out_path.with_name(f"{out_path.stem}.{uuid.uuid4().hex}.part.png")
    try:
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as out:
            image.save(out, format="PNG", compress_level=1)
        try:
            os.replace(partial, out_path)
        except PermissionError:
            # Windows ne remplace pas un fichier ouvert : la même page, rendue
            # au même moment par une autre requête, est déjà en train d'être
            # servie. Elle est complète (écrite de la même façon) : on la garde.
            if not out_path.exists():
                raise
    finally:
        partial.unlink(missing_ok=True)  # déjà renommé : sans effet
    logger.debug("Page rendue : %s", out_path)
    return str(out_path)


def clear_page_cache(pdf_path: str) -> None:
    """Supprime le cache PNG d'un PDF (appelé à la fermeture / réimport)."""
    cache_dir = page_cache_dir(pdf_path)
    if not cache_dir.exists():
        return
    for png in cache_dir.glob("page_*.png"):
        try:
            png.unlink()
        except OSError:
            pass


def clear_reader_cache(pdf_path: str) -> None:
    """Purge les pages rendues d'un PDF SAUF la vignette (page 1, zoom bibliothèque).

    Appelé à la fin d'une session de lecture : on ne conserve durablement que la
    vignette de la bibliothèque ; les pages lues (HD, multi-zoom) sont jetées
    pour borner le stockage disque.
    """
    cache_dir = page_cache_dir(pdf_path)
    if not cache_dir.exists():
        return
    keep = _thumbnail_name()
    for png in cache_dir.glob("page_*.png"):
        if png.name == keep:
            continue
        try:
            png.unlink()
        except OSError:
            pass
