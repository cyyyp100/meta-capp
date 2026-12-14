# services/library.py — Documents, pages et images (lecture).
#
# Frontière entre le frontend/serveur et le stockage des documents + le rendu
# PDFium. Renvoie des dicts JSON-sérialisables ; les coordonnées de recherche
# sont en POINTS PDF, origine haut-gauche (le client met à l'échelle selon le
# zoom d'affichage) — voir pdf_viewer/pdf_document.py pour la convention.
from __future__ import annotations

import errno
import logging
import os
import stat
from collections import OrderedDict
from datetime import datetime, timezone

from config.settings import (
    LIBRARY_DOCUMENT_TITLE_MAX,
    LIBRARY_MAX_DOCUMENTS,
    LIBRARY_SEARCH_LIMIT,
    LIBRARY_SEARCH_POOL,
    LIBRARY_SEARCH_WEIGHT_FILENAME,
    LIBRARY_SEARCH_WEIGHT_KEYWORD,
    LIBRARY_SEARCH_WEIGHT_SUBJECT,
    LIBRARY_SEARCH_WEIGHT_SUMMARY,
)
from db.chapters import get_chapters, save_chapters
from db.documents import delete_document as _delete_document
from db.documents import get_document as _get_document
from db.documents import list_all_documents as _list_all
from db.documents import list_documents_for_search as _list_for_search
from db.documents import list_recent_documents as _list_recent
from db.documents import rename_document as _rename_document
from db.documents import set_bookmark_page as _set_bookmark_page
from db.documents import update_content_hash as _update_content_hash
from db.documents import update_page_count as _update_page_count
from i18n import t
from pdf_viewer.chapter_index import build_chapter_index
from pdf_viewer.page_renderer import clear_page_cache as _clear_page_cache
from pdf_viewer.page_renderer import clear_reader_cache as _clear_reader_cache
from pdf_viewer.page_renderer import page_cache_dir as _page_cache_dir
from pdf_viewer.page_renderer import THUMBNAIL_ZOOM
from pdf_viewer.page_renderer import render_page as _render_page
from pdf_viewer.pdf_document import PdfDocument
from utils.paths import is_unverified, unverified_original
from utils.text import fold

logger = logging.getLogger("services.library")

__all__ = [
    "DocumentFileMissing",
    "file_missing",
    "list_recent_documents",
    "list_all_documents",
    "search_documents",
    "resume",
    "get_document",
    "render_page",
    "page_text",
    "page_blocks",
    "page_words",
    "search_page",
    "clear_reader_cache",
    "forget_all_page_texts",
    "forget_path_caches",
    "delete_document",
    "rename_document",
    "set_bookmark",
    "bookmark_page",
]


class DocumentFileMissing(FileNotFoundError):
    """Le fichier d'un document a quitté son emplacement (déplacé, renommé,
    supprimé). `documents.path` le désigne encore : le serveur répond 410
    `file_missing` (server/app.py) et l'interface propose « Localiser le
    fichier » (services/relink) au lieu d'une erreur 500."""

    def __init__(self, doc_id: int, path: str | None):
        super().__init__(errno.ENOENT, "Fichier du document introuvable", path or "")
        self.doc_id = int(doc_id)


def file_missing(path: str | None) -> bool:
    """Le fichier n'est-il plus à cet emplacement ?

    Seules l'absence (`FileNotFoundError`) et un dossier du chemin devenu
    fichier (`NotADirectoryError`) comptent. Un refus d'accès (protection de la
    vie privée de macOS) ou une erreur d'entrée-sortie (partage réseau qui ne
    répond plus) ne sont pas un déplacement : proposer de « localiser » un
    fichier resté en place serait faux. Un chemin vide ou invalide ne désigne
    aucun fichier. Un chemin qu'une restauration a gardé sans y toucher
    (`utils/paths.mark_unverified`) n'est jamais examiné."""
    if not path or is_unverified(path):
        return True
    try:
        st = os.stat(path)
    except (FileNotFoundError, NotADirectoryError, ValueError):
        return True
    except OSError:
        return False
    return not stat.S_ISREG(st.st_mode)


def _require_file(doc: dict) -> str:
    """Chemin du fichier d'un document, ou `DocumentFileMissing` s'il a disparu.

    Vérifié AVANT le cache PNG : une vignette encore en cache ne doit pas faire
    croire que le document s'ouvre, et le rendu d'un fichier absent créait un
    dossier de cache vide avant d'échouer."""
    path = doc.get("path") or ""
    if file_missing(path):
        raise DocumentFileMissing(doc["id"], path)
    return path


def list_recent_documents(limit: int = 10) -> list[dict]:
    return [_summary(doc) for doc in _list_recent(limit)]


def list_all_documents(limit: int = LIBRARY_MAX_DOCUMENTS) -> list[dict]:
    return [_summary(doc) for doc in _list_all(limit)]


def search_documents(query: str, limit: int = LIBRARY_SEARCH_LIMIT) -> list[dict]:
    """Recherche globale : nom de fichier + résumé généré + mots-clés + matière.

    Filtrage en Python et non en SQL : `LIKE` ne sait pas plier les accents, or
    « equations » doit trouver « Équations différentielles ». La base est locale
    (quelques centaines de documents), on parcourt un lot borné.

    Classement calqué sur `pdf_rag.rank_chunks` : nombre de termes DISTINCTS
    trouvés d'abord (un document qui répond à toute la requête passe devant un
    document qui répète un seul mot), score pondéré ensuite, dernière ouverture
    pour départager.
    """
    from services.brainstorm_search import extract_terms

    terms = extract_terms(query, max_terms=6)
    if not terms:
        # « ia », « c++ », « rn » : requêtes courtes légitimes que le découpage
        # en mots significatifs rejette.
        folded = fold(query)
        if len(folded) < 2:
            return []
        terms = [folded]

    scored: list[tuple[int, int, str, dict]] = []
    for doc in _list_for_search(LIBRARY_SEARCH_POOL):
        haystacks = (
            (fold(doc.get("filename") or ""), LIBRARY_SEARCH_WEIGHT_FILENAME),
            (fold(" ".join(doc.get("keywords") or [])), LIBRARY_SEARCH_WEIGHT_KEYWORD),
            (fold(doc.get("auto_summary") or ""), LIBRARY_SEARCH_WEIGHT_SUMMARY),
            (fold(doc.get("subject") or ""), LIBRARY_SEARCH_WEIGHT_SUBJECT),
        )
        distinct = score = 0
        for term in terms:
            hit = sum(weight for (text, weight) in haystacks if term in text)
            if hit:
                distinct += 1
                score += hit
        if distinct:
            scored.append((distinct, score, doc.get("last_opened") or "", doc))

    scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return [_summary(doc) for (_d, _s, _o, doc) in scored[:limit]]


def resume() -> dict:
    """La carte « Reprendre » : le document qu'on lit, et ce qu'il en reste.

    C'est le document de la dernière séance qui a LU quelque chose — un PDF
    importé hier mais jamais ouvert ne passe pas devant le manuel en cours.
    Rien n'a encore été lu (premier lancement) : le plus récemment ouvert ou
    importé. Bibliothèque vide : `document` nul."""
    from db.sessions import latest_read_document_id
    from services import reading_pace

    doc = None
    try:
        doc_id = latest_read_document_id()
        doc = _get_document(doc_id) if doc_id is not None else None
    except Exception:  # pragma: no cover - la carte se rabat sur le plus récent
        logger.debug("Dernière lecture illisible", exc_info=True)
    if doc is None:
        recent = _list_all(1)
        doc = recent[0] if recent else None
    if doc is None:
        return {"document": None, "remaining": None}
    return {"document": _summary(doc), "remaining": reading_pace.remaining(doc)}


def get_document(doc_id: int) -> dict | None:
    """Détail d'un document : résumé + chapitres + tailles de page (points)."""
    doc = _get_document(doc_id)
    if doc is None:
        return None
    if doc.get("extraction_engine") == "code":
        detail = _summary(doc)
        detail["chapters"] = get_chapters(doc_id)
        # Pas de PDF : tailles de page uniformes (repli avant chargement des blocs).
        detail["page_sizes_pts"] = [[595, 842]] * (doc.get("page_count") or 1)
        return detail
    sizes: list[list[float]] = []
    # Fichier introuvable : le détail part quand même (le lecteur affiche
    # « Localiser le fichier »), sans réveiller PDFium pour un échec certain.
    if not file_missing(doc.get("path")):
        try:
            with PdfDocument(doc["path"]) as pdf:
                sizes = [[w, h] for (w, h) in pdf.page_sizes()]
        except Exception:
            sizes = []
    if sizes and len(sizes) != doc.get("page_count"):
        doc = _resync_rewritten_pdf(doc, len(sizes))
    detail = _summary(doc)
    detail["chapters"] = get_chapters(doc_id)
    detail["page_sizes_pts"] = sizes
    return detail


def _resync_rewritten_pdf(doc: dict, page_count: int) -> dict:
    """Le PDF a été réécrit sur place depuis l'import (rapport LaTeX recompilé…).

    `page_count` fixe la liste des pages du lecteur : resté à l'ancienne valeur,
    il fait demander des pages qui n'existent plus. Le texte de page et l'index
    RAG se revalident seuls sur le mtime ; les chapitres, les PNG (cache
    indexé par le seul chemin) et l'empreinte du contenu non — on refait donc
    ce que ferait un réimport.
    """
    from services.relink import file_digest

    logger.info(
        "PDF réécrit depuis l'import id=%s : %s -> %s pages",
        doc["id"], doc.get("page_count"), page_count,
    )
    _update_page_count(doc["id"], page_count)
    # Restée à l'ancienne version, l'empreinte ferait prendre ce fichier pour un
    # AUTRE au prochain « Localiser » (`different_file`). Illisible : inconnue,
    # la re-liaison se rabat alors sur le nombre de pages.
    try:
        content_hash: str | None = file_digest(doc["path"])
    except OSError:
        content_hash = None
    _update_content_hash(doc["id"], content_hash)
    try:
        save_chapters(doc["id"], build_chapter_index(doc["path"]))
    except Exception:  # pragma: no cover - des chapitres périmés valent mieux qu'un lecteur fermé
        logger.warning("Chapitres non reconstruits pour doc=%s", doc["id"], exc_info=True)
    try:
        _clear_page_cache(doc["path"])
    except OSError:  # pragma: no cover - le cache disque est jetable
        pass
    bookmark = doc.get("bookmark_page")
    return {
        **doc,
        "page_count": page_count,
        "last_page": min(int(doc.get("last_page") or 1), page_count),
        "bookmark_page": None if bookmark is None else min(int(bookmark), page_count),
        "content_hash": content_hash,
    }


def render_page(doc_id: int, page: int, zoom: float = 2.5, *, skip_if_slow: bool = False) -> str | None:
    """Chemin du PNG d'une page (cache disque géré par page_renderer).

    `DocumentFileMissing` si le fichier a disparu — testé APRÈS la nature du
    document : un fichier de code n'a jamais d'image (404), même déplacé.
    `skip_if_slow` : rendu demandé sans geste de l'élève (vignette, image
    jointe au modèle), jamais lancé pour un document marqué lent
    (`slow_marks.SlowDocument`)."""
    doc = _get_document(doc_id)
    if doc is None:
        return None
    if doc.get("extraction_engine") == "code":
        return None  # Document code : pas d'image (rendu texte côté client).
    return _render_page(_require_file(doc), page, zoom, skip_if_slow=skip_if_slow)


def render_thumbnail(doc_id: int) -> str | None:
    """Vignette de la bibliothèque (page 1). Demandée sans geste de l'élève :
    jamais rendue pour un document marqué lent (B5, `slow_marks.SlowDocument`).
    La règle vit ici, pas dans le routeur qui la devinerait du zoom."""
    return render_page(doc_id, 1, THUMBNAIL_ZOOM, skip_if_slow=True)


# Cache du texte de page : {(doc_id, page): (mtime, texte)}, borné, FIFO.
# `page_text` est appelé plusieurs fois par question (contexte LLM, masque,
# densité mathématique du tick d'intervention toutes les 5 s) et chaque appel
# rouvrait le PDF entier via PDFium. Le mtime garde le cache honnête si le
# document est modifié ou réimporté sous le même chemin.
_PAGE_TEXT_CACHE: OrderedDict[tuple[int, int], tuple[float, str]] = OrderedDict()
_PAGE_TEXT_CACHE_MAX = 128


def page_text(doc_id: int, page: int) -> str:
    """Texte d'une page — LE point d'alimentation de tout l'empilement LLM.

    Fichier introuvable : "" et non une exception. Tous les appelants savent
    déjà traiter une page sans texte (page scannée) ; une exception, elle,
    fermait le WebSocket du lecteur et arrêtait le ticker d'intervention."""
    doc = _get_document(doc_id)
    if doc is None or file_missing(doc.get("path")):
        return ""
    key = (int(doc_id), int(page))
    mtime = _mtime(doc.get("path"))
    cached = _PAGE_TEXT_CACHE.get(key)
    if cached is not None and cached[0] == mtime:
        _PAGE_TEXT_CACHE.move_to_end(key)
        return cached[1]

    if doc.get("extraction_engine") == "code":
        from services import code_reader

        text = code_reader.page_text(doc["path"], page)
    else:
        with PdfDocument(doc["path"]) as pdf:
            text = pdf.raw_text(page)

    _PAGE_TEXT_CACHE[key] = (mtime, text)
    _PAGE_TEXT_CACHE.move_to_end(key)
    while len(_PAGE_TEXT_CACHE) > _PAGE_TEXT_CACHE_MAX:
        _PAGE_TEXT_CACHE.popitem(last=False)
    return text


# Ce que montre une page (figures, formules), pour joindre ou non son image au
# modèle (B6) : même clé, même invalidation que le texte des pages.
_PAGE_VISUALS_CACHE: OrderedDict[tuple[int, int], tuple[float, dict]] = OrderedDict()


def page_visuals(doc_id: int, page: int) -> dict:
    """`PdfDocument.page_visuals` d'une page, en cache. `{}` pour un fichier de
    code, un fichier introuvable ou une page illisible : l'appelant décide
    alors sans."""
    doc = _get_document(doc_id)
    if doc is None or doc.get("extraction_engine") == "code" or file_missing(doc.get("path")):
        return {}
    key = (int(doc_id), int(page))
    mtime = _mtime(doc.get("path"))
    cached = _PAGE_VISUALS_CACHE.get(key)
    if cached is not None and cached[0] == mtime:
        _PAGE_VISUALS_CACHE.move_to_end(key)
        return cached[1]
    with PdfDocument(doc["path"]) as pdf:
        visuals = pdf.page_visuals(page)
    _PAGE_VISUALS_CACHE[key] = (mtime, visuals)
    _PAGE_VISUALS_CACHE.move_to_end(key)
    while len(_PAGE_VISUALS_CACHE) > _PAGE_TEXT_CACHE_MAX:
        _PAGE_VISUALS_CACHE.popitem(last=False)
    return visuals


def _forget_page_memory(doc_id: int) -> None:
    """Oublie le texte et les visuels des pages d'un document gardés en mémoire."""
    for cache in (_PAGE_TEXT_CACHE, _PAGE_VISUALS_CACHE):
        for key in [k for k in cache if k[0] == int(doc_id)]:
            cache.pop(key, None)


def _mtime(path: str | None) -> float:
    try:
        return os.path.getmtime(str(path))
    except OSError:
        return 0.0


def page_blocks(doc_id: int, page: int) -> list[dict] | None:
    """Reader blocks d'une page (None si le document n'est pas en blocs)."""
    doc = _get_document(doc_id)
    if doc is None or doc.get("extraction_engine") != "code":
        return None
    from services import code_reader

    return [code_reader.page_block(_require_file(doc), page)]


def page_words(doc_id: int, page: int) -> list[list]:
    """Boîtes de mots d'une page → [[x0, y0, x1, y1, "mot"], …] en points PDF.

    Sert au calque de texte transparent du lecteur web (sélection native).
    """
    doc = _get_document(doc_id)
    if doc is None or doc.get("extraction_engine") == "code":
        return []
    with PdfDocument(_require_file(doc)) as pdf:
        return [[x0, y0, x1, y1, word] for (x0, y0, x1, y1, word) in pdf.words(page)]


def clear_reader_cache(doc_id: int) -> None:
    """Purge les pages rendues du doc (sauf la vignette) — fin de session lecture —,
    et son index de recherche (Ctrl/Cmd+F), qui ne sert qu'au lecteur ouvert."""
    from services import reader_find

    _forget_page_memory(doc_id)
    reader_find.forget(doc_id)
    doc = _get_document(doc_id)
    if doc and doc.get("path"):
        _clear_reader_cache(doc["path"])


def forget_all_page_texts() -> None:
    """Oublie le texte de toutes les pages gardé en mémoire : la base vient
    d'être remplacée (restauration, « Tout effacer »), et un document de la
    nouvelle base peut reprendre l'identifiant d'un ancien."""
    _PAGE_TEXT_CACHE.clear()
    _PAGE_VISUALS_CACHE.clear()


def forget_path_caches(doc_id: int, path: str | None, engine: str | None) -> None:
    """Oublie tout ce qui a été dérivé du fichier à `path` pour ce document :
    texte de page en mémoire, PNG rendus (vignette comprise) et leur dossier,
    une fois vide — le cache disque est indexé par le CHEMIN, il ne servirait
    plus à personne —, et l'index de recherche du lecteur. Partagé par la
    suppression et la re-liaison (services/relink)."""
    from services import reader_find

    _forget_page_memory(doc_id)
    reader_find.forget(doc_id)
    if not path or engine == "code":
        return
    try:
        _clear_page_cache(path)
        _page_cache_dir(path).rmdir()  # n'aboutit que si le dossier est vide
    except OSError:  # le cache disque est jetable
        pass


def delete_document(doc_id: int) -> dict:
    """Retire un document de la bibliothèque.

    Ce qui part : la ligne et tout ce qui n'a de sens que pour ce document
    (sessions de lecture et leurs jauges, questions et réponses, surlignages,
    chapitres — cascade SQL), plus les PNG rendus, vignette comprise, et le
    cache texte. Ce qui reste : les flashcards, qui se détachent du document
    (`document_id = NULL`) parce qu'elles appartiennent aux révisions, et le
    profil métacognitif (`metacog_history` se détache de la session).

    Le fichier source de l'utilisateur n'est jamais touché : on ne l'a jamais
    copié, on n'a pas à l'effacer. Seule exception, la copie d'un document
    ENVOYÉ depuis le navigateur (services/uploads) : elle nous appartient, et
    elle part avec lui. ValueError si le document n'existe pas."""
    doc = _get_document(doc_id)
    if doc is None:
        raise ValueError(t("folders.document_missing"))
    forget_path_caches(doc_id, doc.get("path"), doc.get("extraction_engine"))
    _delete_document(doc_id)
    from services import uploads

    uploads.discard(doc.get("path"))
    return {"deleted": True, "id": int(doc_id)}


def rename_document(doc_id: int, title: str) -> dict:
    """Renomme un document de la bibliothèque (clic droit → Renommer).

    C'est le TITRE qui change, pas le fichier : `documents.path` désigne le
    PDF de l'utilisateur là où il l'a choisi, et on ne le touche jamais (même
    règle qu'à la suppression). Le titre est nettoyé comme un nom de dossier
    (blancs repliés, longueur bornée) ; vide, il est refusé — un document sans
    nom serait introuvable dans la recherche, qui pèse le titre en premier.
    Renvoie le détail à jour. ValueError si le document n'existe pas ou si le
    titre est vide."""
    if _get_document(doc_id) is None:
        raise ValueError(t("folders.document_missing"))
    clean = " ".join(str(title or "").split())[:LIBRARY_DOCUMENT_TITLE_MAX]
    if not clean:
        raise ValueError(t("library.title_empty"))
    _rename_document(doc_id, clean)
    return get_document(doc_id) or {"id": int(doc_id)}


def bookmark_page(doc: dict) -> int | None:
    """Le marque-page de `doc`, s'il désigne une page du document ; sinon None.

    Une seule lecture pour tout ce qui en part — la page d'ouverture du
    lecteur, la carte « Reprendre », le temps restant. `update_page_count`
    borne déjà la colonne, mais un `page_count` inconnu (0) ou une ligne
    écrite à la main ne doivent pas faire ouvrir le lecteur hors du document."""
    raw = doc.get("bookmark_page")
    if raw is None:
        return None
    try:
        page = int(raw)
    except (TypeError, ValueError):
        return None
    return page if 1 <= page <= int(doc.get("page_count") or 0) else None


def set_bookmark(doc_id: int, page: int | None) -> dict:
    """Pose, déplace ou retire (`page` None) le marque-page du document.

    Un seul par document : le poser ailleurs le déplace. C'est un geste de
    l'élève, distinct de `last_page` (la page dominante à la fermeture, qui
    bouge seule). La page est contrôlée contre `page_count` en base, sans
    ouvrir le fichier — un document dont le fichier a disparu garde son
    marque-page. Renvoie le détail à jour. ValueError si le document n'existe
    pas ou si la page n'en fait pas partie."""
    doc = _get_document(doc_id)
    if doc is None:
        raise ValueError(t("folders.document_missing"))
    if page is not None and not 1 <= int(page) <= int(doc.get("page_count") or 0):
        raise ValueError(t("library.bookmark_page_invalid"))
    _set_bookmark_page(doc_id, None if page is None else int(page))
    logger.info("Marque-page doc=%s : %s", doc_id, page if page is not None else "retiré")
    return get_document(doc_id) or {"id": int(doc_id)}


def search_page(doc_id: int, page: int, needle: str) -> list[list[float]]:
    """Rects (x0, y0, x1, y1) en points PDF où `needle` apparaît sur la page."""
    doc = _get_document(doc_id)
    if doc is None or doc.get("extraction_engine") == "code":
        return []
    with PdfDocument(_require_file(doc)) as pdf:
        return [list(rect) for rect in pdf.search_text(page, needle)]


def _local_import_date(created_at: str) -> str:
    """`documents.created_at` vient du `datetime('now')` de SQLite, donc en UTC,
    alors que `last_opened` est déjà local. Sans cette conversion, un import passé
    après 22 h (heure d'été) s'afficherait la veille dans la bibliothèque."""
    if not created_at:
        return ""
    try:
        utc = datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return created_at
    return utc.astimezone().isoformat(timespec="seconds")


def _last_known_folder(path: str | None) -> str | None:
    """Dossier où était le fichier, pour aider à le retrouver (`~` = dossier
    personnel). Rien pour une copie envoyée par le navigateur : son dossier
    est celui des données de l'application, l'utilisateur ne l'a jamais choisi."""
    if not path:
        return None
    if is_unverified(path):
        # Un chemin réseau gardé par une restauration : son dossier d'origine,
        # par le seul texte, sans jamais l'examiner.
        return os.path.dirname(unverified_original(path)) or None
    from services import uploads

    if uploads.is_upload(path):
        return None
    folder = os.path.dirname(path)
    home = os.path.expanduser("~")
    try:
        relative = os.path.relpath(folder, home)
    except ValueError:  # Windows : autre lecteur que le dossier personnel
        return folder
    if relative == os.curdir:
        return "~"
    if relative == os.pardir or relative.startswith(os.pardir + os.sep):
        return folder
    return os.path.join("~", relative)


def _summary(doc: dict) -> dict:
    missing = file_missing(doc.get("path"))
    return {
        "id": doc["id"],
        "title": doc.get("filename") or "",
        "filename": doc.get("filename") or "",
        "page_count": doc.get("page_count") or 0,
        "last_page": doc.get("last_page") or 1,
        # Posé par l'élève (v44) ; null sans marque-page ou hors du document.
        "bookmark_page": bookmark_page(doc),
        "subject": doc.get("subject"),
        "last_opened": doc.get("last_opened") or "",
        # `created_at` est absent du ON CONFLICT DO UPDATE de `upsert_document` :
        # il date le PREMIER import et survit aux ré-ouvertures. D'où le nom exposé.
        "imported_at": _local_import_date(doc.get("created_at") or ""),
        # Le frontend branche le lecteur en blocs (fichiers de code) sur ce champ.
        "extraction_engine": doc.get("extraction_engine"),
        # Rangement et classification automatique (v26). Sans ces clés, rien
        # n'atteint le frontend : ce dict EST le contrat d'API du document.
        "folder_id": doc.get("folder_id"),
        "summary": doc.get("auto_summary") or "",
        "keywords": doc.get("keywords") or [],
        "digest_status": doc.get("digest_status") or "none",
        # Fichier déplacé, renommé ou supprimé depuis l'import : la carte et le
        # lecteur proposent « Localiser le fichier » (services/relink).
        "file_missing": missing,
        # Empreinte du contenu. Le frontend en versionne l'URL des pages : le PNG
        # est servi `immutable`, et une re-liaison vers une autre version du
        # fichier ne doit pas laisser l'ancienne image dans le cache du navigateur.
        "content_hash": doc.get("content_hash"),
        "last_known_folder": _last_known_folder(doc.get("path")) if missing else None,
    }
