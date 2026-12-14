# services/intensive.py — Le mode Intensif (lot G)
#
# L'Intensif vérifie la compréhension unité par unité (pdf_viewer/units) : on
# lit une unité, on répond à sa question, et l'unité est validée. Une page n'est
# validée qu'à son passage en Intensif ; l'avance ne va que jusqu'à la première
# unité non validée ; le lecteur reprend là où l'Intensif s'est arrêté, sans
# rien demander ; « Commencer à un chapitre » déplace le départ.
#
# Ce module tient la politique (unités, état, validation, questions) ; le lecteur
# (server/routers/reading.py) et l'interface ne font que l'appliquer.
from __future__ import annotations

import functools
import hashlib
import logging
import random
import re
import threading
from collections import OrderedDict
from typing import Callable

from config.settings import (
    INTENSIVE_PREFETCH_TASK,
    INTENSIVE_PREPARE_PENDING_MAX,
    INTENSIVE_QUESTION_CACHE_PAGES,
    INTENSIVE_QUESTION_WAIT_S,
    INTENSIVE_SCAN_PAGES_MAX,
)
from db import intensive as store
from db.documents import get_document
from i18n import t
from services import library

logger = logging.getLogger("services.intensive")

# Version du découpage (pdf_viewer/units) : la changer invalide le cache des
# unités, jamais la progression (qui suit l'empreinte des pages).
UNITS_VERSION = 1

__all__ = [
    "UNITS_VERSION", "page_units", "page_view", "state", "validate", "set_start", "unit_question",
    "prepare_page", "fallback_question", "forget",
]


class IntensiveError(LookupError):
    """Document introuvable, ou sans unités de lecture (fichier de code)."""


def _document(doc_id: int) -> dict:
    doc = get_document(int(doc_id))
    if doc is None or doc.get("extraction_engine") == "code":
        raise IntensiveError("document")
    return doc


def _content_key(doc: dict) -> str:
    """L'empreinte du fichier (`documents.content_hash`) ; à défaut, son chemin
    et sa date — une base d'avant les empreintes reste servie."""
    if doc.get("content_hash"):
        return str(doc["content_hash"])
    import os

    try:
        stamp = os.path.getmtime(str(doc.get("path")))
    except OSError:
        stamp = 0.0
    return hashlib.sha1(f"{doc.get('path')}|{stamp}".encode("utf-8", "replace")).hexdigest()


def _text_hash(text: str) -> str:
    return hashlib.sha1(" ".join((text or "").split()).encode("utf-8", "replace")).hexdigest()[:16]


def page_units(doc_id: int, page: int, *, with_text: bool = False) -> list[dict]:
    """Les unités d'une page : `[{rank, rect, chars, text_hash}]` (+ `text`).

    Mises en cache par empreinte du fichier et version du découpage ; le texte
    n'est jamais stocké, il est relu du PDF quand on le demande."""
    doc = _document(doc_id)
    key = _content_key(doc)
    cached = store.cached_units(key, int(page), UNITS_VERSION)
    if cached is not None and not with_text:
        return cached
    from pdf_viewer.pdf_document import PdfDocument

    with PdfDocument(library._require_file(doc)) as pdf:
        units = pdf.reading_units(int(page))
    light = [
        {"rank": u["rank"], "rect": u["rect"], "chars": len(u["text"]), "text_hash": _text_hash(u["text"])}
        for u in units
    ]
    if cached is None:
        store.store_units(key, int(page), UNITS_VERSION, light)
    if with_text:
        return [{**entry, "text": unit["text"]} for entry, unit in zip(light, units)]
    return light


def _page_hash(doc_id: int, page: int) -> str:
    return _text_hash(library.page_text(int(doc_id), int(page)) or "")


def _valid_progress(doc_id: int, doc: dict) -> dict[int, dict[int, str]]:
    """La progression qui vaut encore : un PDF remplacé ne perd que les pages
    dont le texte a changé (les autres sont rattachées à la nouvelle empreinte)."""
    key = _content_key(doc)
    pages: dict[int, dict[int, str]] = {}
    checked: dict[int, bool] = {}
    for row in store.progress(int(doc_id)):
        page = int(row["page"])
        if row["content_hash"] != key:
            if page not in checked:
                same = _page_hash(doc_id, page) == row["page_hash"]
                checked[page] = same
                if same:
                    store.refresh_content_hash(int(doc_id), page, key)
                else:
                    store.drop_page(int(doc_id), page)
                    logger.info("Intensif : page %s du document %s modifiée, validation retirée", page, doc_id)
            if not checked[page]:
                continue
        pages.setdefault(page, {})[int(row["rank"])] = row["status"]
    return pages


def state(doc_id: int) -> dict:
    """Où en est l'Intensif dans ce document.

    `current` : la première unité non validée à partir de la page de départ —
    là où le lecteur reprend (None : tout est validé). `unlocked_until` : la page
    jusqu'où l'on peut avancer. Une page sans unité (scan) se passe librement.

    Au plus INTENSIVE_SCAN_PAGES_MAX pages pas encore découpées sont lues par
    appel : au-delà, `searching` dit que la recherche continue (l'interface
    redemande) — une longue suite de scans ne tient pas une requête des
    minutes. `empty` : de la page de départ à la fin, rien à valider."""
    doc = _document(doc_id)
    page_count = int(doc.get("page_count") or 0)
    done = _valid_progress(doc_id, doc)
    start = max(1, min(store.start_page(int(doc_id)), max(1, page_count)))
    key = _content_key(doc)
    current = None
    searching = False
    seen_units = False
    reached = page_count
    fresh = 0
    for page in range(start, page_count + 1):
        units = store.cached_units(key, page, UNITS_VERSION)
        if units is None:
            if fresh >= INTENSIVE_SCAN_PAGES_MAX:
                searching = True
                reached = page - 1
                break
            fresh += 1
            units = page_units(doc_id, page)
        seen_units = seen_units or bool(units)
        missing = [u["rank"] for u in units if u["rank"] not in done.get(page, {})]
        if missing:
            current = {"page": page, "rank": missing[0], "units": len(units)}
            break
    validated_pages = 0
    for page, ranks in done.items():
        units = store.cached_units(_content_key(doc), page, UNITS_VERSION)
        if units is not None and units and all(u["rank"] in ranks for u in units):
            validated_pages += 1
    review = [
        {"page": page, "rank": rank} for page, ranks in sorted(done.items()) for rank, status in sorted(ranks.items())
        if status == "review"
    ]
    return {
        "current": current,
        "unlocked_until": current["page"] if current else max(start, reached),
        "start_page": start,
        "pages_validated": validated_pages,
        "page_count": page_count,
        "review": review,
        "searching": searching,
        "empty": current is None and not searching and not seen_units and not done,
    }


def page_view(doc_id: int, page: int) -> list[dict]:
    """Les unités d'une page avec leur statut (« valid », « review », ou None),
    pour le voile et la barre de l'Intensif."""
    doc = _document(doc_id)
    done = _valid_progress(doc_id, doc).get(int(page), {})
    return [{"rank": u["rank"], "rect": u["rect"], "status": done.get(u["rank"])} for u in page_units(doc_id, page)]


def validate(doc_id: int, page: int, rank: int, status: str = "valid") -> dict:
    """Valide une unité (« valid », ou « review » si l'élève a bloqué)."""
    if status not in ("valid", "review"):
        raise ValueError(status)
    doc = _document(doc_id)
    if not any(u["rank"] == int(rank) for u in page_units(doc_id, page)):
        raise IntensiveError("unit")
    store.set_unit(int(doc_id), int(page), int(rank), status, _content_key(doc), _page_hash(doc_id, page))
    return state(doc_id)


def set_start(doc_id: int, page: int) -> dict:
    """« Commencer à un chapitre » : l'Intensif reprend à cette page."""
    doc = _document(doc_id)
    page_count = int(doc.get("page_count") or 0)
    store.set_start_page(int(doc_id), max(1, min(int(page), max(1, page_count))))
    return state(doc_id)


# ── Questions ────────────────────────────────────────────────────────────────
# Un seul appel au modèle par page, préparé pendant la lecture de la page
# d'avant (en fond), gardé en mémoire le temps de la séance.

_QUESTIONS: OrderedDict[tuple, dict] = OrderedDict()
_PENDING: set[tuple] = set()
# Qui attend une page en cours de préparation : la question demandée pendant
# que sa page se prépare en fond est servie à la fin de cette préparation.
_WAITERS: dict[tuple, list[Callable[[dict], None]]] = {}
_LOCK = threading.Lock()


def _cache_key(doc_id: int, page: int, doc: dict) -> tuple:
    return int(doc_id), int(page), _content_key(doc)


def forget(doc_id: int | None = None) -> None:
    """Oublie les questions préparées (document supprimé, base remplacée)."""
    with _LOCK:
        for key in [k for k in _QUESTIONS if doc_id is None or k[0] == int(doc_id)]:
            _QUESTIONS.pop(key, None)


def _store_questions(key: tuple, questions: dict) -> None:
    with _LOCK:
        _QUESTIONS[key] = questions
        _QUESTIONS.move_to_end(key)
        while len(_QUESTIONS) > INTENSIVE_QUESTION_CACHE_PAGES:
            _QUESTIONS.popitem(last=False)


def prepare_page(
    doc_id: int,
    page: int,
    *,
    generator: Callable | None = None,
    background: bool = True,
    on_done: Callable[[dict], None] | None = None,
    units: list[dict] | None = None,
) -> bool:
    """Prépare les questions d'une page (un appel), en fond par défaut. Sans
    modèle, ou sans réponse exploitable, la page garde des questions de secours.

    Renvoie True si `on_done` sera appelé (une fois) : tout de suite si la
    page est prête, à la fin de sa préparation si elle est en cours — la
    question demandée pendant que sa page se préparait en fond n'est jamais
    perdue. False : rien à servir (document ou page illisible, page sans
    unité, ou préparation en fond refusée). En fond, au plus
    INTENSIVE_PREPARE_PENDING_MAX pages à la fois ; au-delà, la page se
    préparera quand on la demandera. `units` : celles déjà lues (avec texte)."""
    from llm import ollama_client

    if background and ollama_client.background_suspended(INTENSIVE_PREFETCH_TASK):
        # Mode économe : pas de génération que personne n'a demandée devant la
        # question de l'élève ; la page se préparera quand on la demandera.
        return False
    try:
        doc = _document(doc_id)
    except Exception:
        logger.debug("Intensif : page %s non préparée", page, exc_info=True)
        return False
    key = _cache_key(doc_id, page, doc)
    with _LOCK:
        ready = _QUESTIONS.get(key)
        if ready is None and key in _PENDING:
            if on_done is not None:
                _WAITERS.setdefault(key, []).append(on_done)
            return True
        if ready is None and background and len(_PENDING) >= INTENSIVE_PREPARE_PENDING_MAX:
            logger.debug("Intensif : page %s non préparée en fond (%s en cours)", page, len(_PENDING))
            return False
    if ready is not None:
        if on_done is not None:
            on_done(ready)
        return True
    if units is None:
        try:
            units = page_units(doc_id, page, with_text=True)
        except Exception:
            logger.debug("Intensif : page %s illisible", page, exc_info=True)
            return False
    if not units:
        return False
    with _LOCK:
        ready = _QUESTIONS.get(key)
        if ready is None:
            if on_done is not None:
                _WAITERS.setdefault(key, []).append(on_done)
            if key in _PENDING:
                # Lancée par un autre fil pendant la lecture du PDF.
                return True
            _PENDING.add(key)
    if ready is not None:
        # Préparée par un autre fil pendant la lecture du PDF.
        if on_done is not None:
            on_done(ready)
        return True

    # Un rappel en double (réponse puis délai dépassé) ne sert pas deux fois.
    once = threading.Lock()

    def done(result) -> None:
        if not once.acquire(blocking=False):
            return
        questions = result if isinstance(result, dict) else {}
        _store_questions(key, questions)
        with _LOCK:
            _PENDING.discard(key)
            waiters = _WAITERS.pop(key, [])
        for waiter in waiters:
            try:
                waiter(questions)
            except Exception:
                logger.exception("Intensif : question de la page %s non servie", page)

    def failed(_message: str) -> None:
        done({})

    context = {"units": [{"rank": u["rank"], "text": u["text"]} for u in units], "doc_title": doc.get("title") or ""}
    run = generator
    if run is None:
        task = INTENSIVE_PREFETCH_TASK if background else "intensive_questions"
        run = functools.partial(ollama_client.generate_intensive_questions_async, label=task)
    try:
        if background:
            with ollama_client.background_tasks():
                run(context, done, failed)
        else:
            run(context, done, failed)
    except Exception:
        # Un appel qui lève avant d'enfiler : la page ne reste pas « en cours »
        # pour toujours, et qui l'attendait reçoit les questions de secours.
        logger.exception("Intensif : préparation de la page %s impossible", page)
        done({})
    return True


def unit_question(
    doc_id: int,
    page: int,
    rank: int,
    on_ready: Callable[[dict], None],
    *,
    generator: Callable | None = None,
    wait_s: float | None = None,
) -> None:
    """La question d'une unité, servie UNE fois : celle préparée pour la page.

    Sa page n'est pas prête (G8 : un appel par page prend une à trois minutes
    sur un modèle local) : sa préparation est lancée — ou attendue si elle est
    en cours — au plus INTENSIVE_QUESTION_WAIT_S ; au-delà, la question de
    secours (un QCM à trous, corrigé sur place) est servie tout de suite. La
    préparation continue et sert les unités suivantes : on n'attend pas le
    modèle pour une question fermée."""
    doc = _document(doc_id)
    key = _cache_key(doc_id, page, doc)
    units = page_units(doc_id, page, with_text=True)
    unit = next((u for u in units if u["rank"] == int(rank)), None)
    if unit is None:
        raise IntensiveError("unit")
    once = threading.Lock()

    def serve(questions: dict) -> None:
        if not once.acquire(blocking=False):
            return  # déjà servie (secours après l'attente, puis la page arrive)
        question = (questions or {}).get(int(rank)) or fallback_question(unit["text"], [u["text"] for u in units])
        on_ready({**question, "intensive": {"page": int(page), "rank": int(rank)}})

    with _LOCK:
        ready = _QUESTIONS.get(key)
    if ready is not None:
        serve(ready)
        return
    if not prepare_page(doc_id, page, generator=generator, background=False, on_done=serve, units=units):
        # Rien ne viendra de la préparation (document retiré entre-temps…) :
        # la question de secours, plutôt qu'une attente sans fin.
        serve({})
        return
    grace = INTENSIVE_QUESTION_WAIT_S if wait_s is None else wait_s
    timer = threading.Timer(max(0.0, grace), serve, args=({},))
    timer.daemon = True
    timer.start()


_TERM_RE = re.compile(r"\b[^\W\d_][\w'-]{5,}\b", re.UNICODE)


def fallback_question(text: str, page_texts: list[str], seed: int | None = None) -> dict:
    """Une question à trous, sans modèle : un terme long de l'unité est masqué
    dans sa phrase, à retrouver parmi d'autres termes de la page. C'est un QCM,
    corrigé sur place (B7) ; l'explication est la phrase entière."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", " ".join((text or "").split())) if len(s.strip()) > 40]
    rnd = random.Random(seed if seed is not None else len(text))
    pool = [t for t in _TERM_RE.findall(" ".join(page_texts)) if t.lower() not in {"cette", "comme", "which", "there"}]
    for sentence in sorted(sentences, key=len, reverse=True)[:3]:
        terms = sorted(set(_TERM_RE.findall(sentence)), key=len, reverse=True)
        if not terms:
            continue
        answer = terms[0]
        others = sorted({t for t in pool if t.lower() != answer.lower()}, key=lambda t: (abs(len(t) - len(answer)), t))
        distractors = others[:3]
        if len(distractors) < 2:
            continue
        choices = [answer, *distractors]
        rnd.shuffle(choices)
        blanked = sentence.replace(answer, "____", 1)
        return {
            "question_type": "qcm",
            "question": t("intensive.fallback_cloze", sentence=blanked),
            "choices": choices,
            "expected_answer": answer,
            "explanation": sentence,
            "flashcard": None,
            "fallback": True,
        }
    # Rien d'exploitable (unité trop courte) : on demande de reformuler.
    return {
        "question_type": "open",
        "question": t("intensive.fallback_restate"),
        "choices": [],
        "expected_answer": " ".join((text or "").split())[:400],
        "explanation": "",
        "flashcard": None,
        "fallback": True,
    }
