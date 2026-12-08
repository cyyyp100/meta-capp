# pdf_viewer/engine.py — Accès sérialisé au moteur PDFium
#
# **PDFium n'est pas thread-safe, et son état est GLOBAL au processus.** Deux
# threads qui ouvrent chacun leur document en même temps ne se gênent pas : ils
# renvoient un « Data format error » sur un fichier parfaitement valide, ou font
# carrément tomber le processus (`Abort trap: 6`). PyMuPDF tolérait cet usage,
# PDFium non — c'est le seul point où le remplacement n'était pas un swap 1-pour-1.
#
# Le backend est mono-thread par conception côté SQLite et côté file LLM, mais
# **pas côté HTTP** : FastAPI exécute chaque endpoint synchrone dans un thread du
# pool, et le lecteur réclame plusieurs pages en parallèle dès qu'on scrolle
# (`page/N.png`, `page/N/words`). D'où ce verrou unique.
#
# Il est tenu pendant **toute la durée d'un accès** (ouverture → fermeture), pas
# seulement autour d'un appel : les handles de page et de texte ne restent
# valides que tant qu'aucun autre thread n'entre dans la bibliothèque.
#
# Même politique que la file LLM sérialisée (`llm/ollama_client.py`) : un seul
# consommateur d'une ressource native à la fois. Le coût est négligeable — un
# rendu de page A4 tient en ~0,03 s — pour un PDF honnête.
#
# **Un PDF hostile (B5).** Son auteur choisit ses flux de contenu : un fichier
# de 3 Ko fait de formulaires imbriqués tient PDFium plus de 40 s sur une seule
# page (mesuré le 2026-12-08), et rien ne peut interrompre un appel natif en
# cours. Ce module ne l'arrête donc pas ; il en limite les effets :
#   - une attente du verrou est bornée (`PDFIUM_LOCK_WAIT_S`), et au plus
#     `PDFIUM_MAX_WAITERS` accès attendent à la fois. Au-delà, `PdfiumBusy`
#     (503 côté HTTP) : les requêtes d'images n'accaparent plus les fils du
#     serveur, les autres routes répondent toujours (supprimer le document
#     fautif, par exemple) ;
#   - un accès qui garde le verrou plus de `PDFIUM_SLOW_HOLD_S` marque son
#     document « lent » sur disque (`slow_marks`), pendant qu'il tourne encore :
#     sa vignette n'est plus rendue d'office, même après un redémarrage.
from __future__ import annotations

import logging
import threading
import time

from config import settings

logger = logging.getLogger("pdf_viewer.engine")

# RLock et non Lock : un même thread peut légitimement imbriquer deux accès
# (un rendu de page demandé au milieu de l'indexation d'un document).
PDFIUM_LOCK = threading.RLock()

# Valeur par défaut de `wait_s` : `settings.PDFIUM_LOCK_WAIT_S`, lu à l'appel.
DEFAULT_WAIT = object()


class PdfiumBusy(TimeoutError):
    """Le verrou PDFium n'a pas pu être pris à temps : un autre document
    l'occupe. Un état passager (503), pas une panne."""


_state = threading.Lock()
_waiters = 0
# L'accès en cours, le plus extérieur : {thread, path, since, depth, marked}.
# Écrit par le seul fil qui tient le verrou, lu par les autres (une référence :
# lecture atomique).
_holder: dict | None = None
_watchdog: threading.Thread | None = None


def acquire(path: str | None, wait_s: float | None | object = DEFAULT_WAIT) -> None:
    """Prend le verrou pour un accès au document `path`.

    `wait_s` : attente maximale (défaut `PDFIUM_LOCK_WAIT_S`, None : sans fin).
    `PdfiumBusy` si l'attente dépasse ce délai, ou si `PDFIUM_MAX_WAITERS` accès
    attendent déjà. Une ré-entrée du fil qui tient le verrou ne compte jamais."""
    global _waiters, _holder
    me = threading.get_ident()
    holder = _holder
    if holder is not None and holder["thread"] == me:
        PDFIUM_LOCK.acquire()
        holder["depth"] += 1
        return
    if not PDFIUM_LOCK.acquire(blocking=False):
        limit = settings.PDFIUM_LOCK_WAIT_S if wait_s is DEFAULT_WAIT else wait_s
        with _state:
            if _waiters >= settings.PDFIUM_MAX_WAITERS:
                raise PdfiumBusy("trop d'accès PDFium en attente")
            _waiters += 1
        try:
            got = PDFIUM_LOCK.acquire(timeout=-1 if limit is None else max(0.0, float(limit)))
        finally:
            with _state:
                _waiters -= 1
        if not got:
            raise PdfiumBusy("verrou PDFium occupé")
    _holder = {"thread": me, "path": path, "since": time.monotonic(), "depth": 1, "marked": False}
    _ensure_watchdog()


def release() -> None:
    """Rend le verrou pris par `acquire`. Le dernier rendu d'un accès qui l'a
    gardé trop longtemps marque son document lent (s'il ne l'est pas déjà)."""
    global _holder
    holder = _holder
    try:
        if holder is not None and holder["thread"] == threading.get_ident():
            holder["depth"] -= 1
            if holder["depth"] <= 0:
                _holder = None
                held = time.monotonic() - holder["since"]
                if held > settings.PDFIUM_SLOW_HOLD_S and not holder["marked"]:
                    holder["marked"] = True
                    _mark_slow(holder["path"], held)
    finally:
        PDFIUM_LOCK.release()


def waiting() -> int:
    """Accès en attente du verrou (tests, diagnostics)."""
    return _waiters


def _mark_slow(path: str | None, held: float) -> None:
    if not path:
        return
    try:
        from pdf_viewer import slow_marks

        if slow_marks.is_marked(path):
            return
        slow_marks.mark(path)
        logger.warning("Document lent pour PDFium (%.0f s sous le verrou) : vignette suspendue", held)
    except Exception:
        logger.warning("Marque « document lent » impossible", exc_info=True)


def _ensure_watchdog() -> None:
    """Fil de garde : marque le document d'un accès qui dure, PENDANT qu'il
    dure. Un accès qui ne finit jamais (l'élève quitte l'appli de force) laisse
    ainsi sa marque, et le prochain lancement ne relance pas sa vignette."""
    global _watchdog
    if _watchdog is not None and _watchdog.is_alive():
        return
    with _state:
        if _watchdog is not None and _watchdog.is_alive():
            return
        _watchdog = threading.Thread(target=_watch, name="pdfium-watchdog", daemon=True)
        _watchdog.start()


def _watch() -> None:
    while True:
        time.sleep(1.0)
        holder = _holder
        if holder is None or holder["marked"]:
            continue
        held = time.monotonic() - holder["since"]
        if held > settings.PDFIUM_SLOW_HOLD_S:
            holder["marked"] = True
            _mark_slow(holder["path"], held)
