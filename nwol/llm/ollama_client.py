# llm/ollama_client.py — Client HTTP Ollama local
from __future__ import annotations

import base64
import bisect
import http.client
import itertools
import json
import logging
import queue
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator
from config import question_types
from config.settings import (
    OLLAMA_BACKGROUND_TASKS,
    OLLAMA_EMBED_MODEL,
    OLLAMA_EMBED_TIMEOUT,
    OLLAMA_EMBED_URL,
    OLLAMA_URL,
    keep_alive,
    task_options,
    task_timeout_s,
    task_wall_timeout_s,
)
from config.subjects import detect_language
from i18n import current_lang, t
from llm import throughput
from utils import loopback_owner
from llm.prompts import (
    build_system_prompt,
    build_assistant_answer_prompt,
    build_chapter_summary_prompt,
    build_curiosity_hook_prompt,
    build_evaluation_prompt,
    build_flashcard_check_prompt,
    build_flashcard_prompt,
    build_intensive_questions_prompt,
    build_selection_flashcards_prompt,
    build_intervention_prompt,
    build_meta_cognition_analysis_prompt,
    build_profile_analysis_prompt,
    build_question_prompt,
    build_quiz_distractors_prompt,
    build_quiz_session_analysis_prompt,
    build_rephrasing_prompt,
    build_session_summary_prompt,
    build_document_digest_prompt,
    page_image_attached,
)
from llm.schema_json import (
    parse_chapter_summary,
    parse_curiosity_hook,
    parse_evaluation,
    parse_flashcard,
    parse_flashcard_check,
    parse_intensive_questions,
    parse_selection_flashcards,
    parse_follow_up,
    parse_intervention,
    parse_meta_cognition_analysis,
    parse_profile_analysis,
    parse_question,
    parse_quiz_distractors,
    parse_quiz_session_analysis,
    parse_rephrasing,
    parse_session_summary,
    parse_document_digest,
)

logger = logging.getLogger("LLM")

Parser = Callable[[str], dict | None]
_CHUNK_MAX_CHARS = 1500
_IMAGE_MAX_BYTES = 500_000

# File de priorité LLM — sérialise toutes les requêtes Ollama sur un worker unique.
# Valeur basse = priorité haute. Ordre : bilan de sortie > Q&A > fond.
_TASK_PRIORITY: dict[str, int] = {
    # Bilan du sas de sortie : la session est close (`services.session.end_session`
    # a déjà purgé la file), l'étudiant n'attend plus que lui. Au-dessus de tout
    # ce que le lecteur pourrait encore enfiler avant que son WebSocket se ferme.
    "session_summary":          1,
    "question":                 2,
    # Questions d'une page en Intensif : attendues quand l'élève est sur la
    # page (sinon préparées en fond, cf. services/intensive.prepare_page).
    "intensive_questions":      2,
    # La même, préparée en fond pour la page suivante : enfilée sous
    # `background_tasks()` (décalage de fond), suspendue en mode économe.
    "intensive_prefetch":       2,
    "assistant_answer":         3,
    "evaluation":               4,
    "rephrasing":               5,
    "flashcard_standalone":     5,
    # Règles de langue d'une carte manuelle : travail de fond, la carte est déjà
    # créée et utilisable telle que saisie. Cède le pas à tout ce qui est attendu.
    "flashcard_lang_rules":     6,
    # Relecture hebdomadaire des cartes : personne ne l'attend.
    "flashcard_check":          7,
    "quiz_distractors":         5,
    "quiz_analysis":            6,
    "assistant_intervention":   6,
    # Fiche d'un document fraîchement importé : travail de fond, joué pendant que
    # l'utilisateur ouvre déjà le PDF. Doit céder le pas à TOUT ce qui est
    # interactif — une question du lecteur ne doit jamais attendre derrière elle.
    "document_digest":          7,
    # ── Module langue, flux hérité ───────────────────────────────────────────
    # TOUTES les tâches `lang_*` sont déclarées (défaut n° 8 : quatre d'entre
    # elles retombaient à 6 par défaut). Ce que l'apprenant attend l'écran
    # ouvert (sa correction, le test, le thème de la séance) passe devant le
    # préchargement de l'exercice suivant : à priorité égale, une correction
    # attendait jusqu'à ~80 s derrière lui.
    "lang_correction":          5,
    "lang_placement":           5,
    "lang_placement_eval":      5,
    "lang_lesson_plan":         5,
    "lang_revision_quiz":       7,
    "lang_content_dialogue":    7,
    "lang_content_reading":     7,
    "lang_content_vocab":       7,
    "lang_content_phonetics":   7,
    "lang_content_translation": 7,
    "lang_content_dictation":   7,
    "lang_content_production":  7,
    "lang_content_writing":     7,
    "lang_content_cloze":       7,
    "lang_content_ordering":    7,
    "lang_content_matching":    7,
    "lang_content_transform":   7,
    # ── Module langue, méthode feuilleton (G17) ──────────────────────────────
    # Aucune tâche interactive : une séance n'attend jamais Clikoda. La
    # génération d'un épisode passe après tout ce que le lecteur demande, mais
    # devant la fiche d'un document importé (7).
    "lang_story_bible":         6,
    "lang_story_arc":           6,
    "lang_episode_text":        6,
    "lang_episode_text_hanzi":  6,
    "lang_episode_glossary":    6,
    "lang_episode_glossary_pron": 6,
    "lang_episode_notes_point": 6,
    # La leçon du point s'écrit APRÈS son épisode : elle cède le pas à tout
    # épisode en file (6) — un épisode prêt compte plus qu'une leçon prête.
    "lang_point_lesson":        7,
    # La correction d'une expression écrite est attendue à l'écran de fin : elle
    # passe devant les appels d'épisode en file, sans interrompre celui en cours
    # (un seul worker, aucune préemption).
    "lang_writing_feedback":    5,
    # L'accroche du sas d'entrée s'écrit pendant le sas, qui ne l'attend pas
    # mais ne dure qu'une minute : même rang que la correction.
    "lang_episode_hook":        5,
    # Analyse hebdomadaire : usage interne, rien ne l'attend.
    "lang_weekly_analysis":     8,
    # Mesure du débit au démarrage (`calibrate_throughput`) : quelques secondes,
    # et elle doit passer AVANT les tâches de fond qu'elle sert à dimensionner.
    "calibration":              0,
}


def _task_domain(label: str) -> str:
    """Domaine d'annulation d'une tâche. Fermer le lecteur PDF coupe ses
    générations, jamais la pré-génération d'un épisode de langue (G18) : les
    deux vivent dans la même file, pas dans le même écran."""
    return "lang" if (label or "").startswith("lang_") else "default"


# ── Travail de fond ──────────────────────────────────────────────────────────
# Une tâche que PERSONNE n'attend à l'écran (la finalisation, au démarrage, des
# lectures quittées en fermant le logiciel) s'enfile dans `background_tasks()`.
# Elle y garde son label — donc son budget, ses options, son prompt — mais :
#   * sa priorité est décalée de `_BACKGROUND_PRIORITY_OFFSET` : elle passe après
#     TOUT ce qu'un écran attend, et les tâches de fond gardent leur ordre entre
#     elles. Le bilan d'une séance reprise partait à la priorité du sas de sortie
#     (1), devant chaque question et chaque intervention du lecteur ;
#   * elle vit dans le domaine « background » : fermer le lecteur ne coupe pas un
#     travail qu'il n'a pas demandé ;
#   * un appel synchrone (`services/llm_bridge.run_llm_sync`) n'y compte pas son
#     temps de file dans son budget, comme les autres appelants de fond.
_BACKGROUND_PRIORITY_OFFSET = 100
_BACKGROUND_DOMAIN = "background"
_BACKGROUND = threading.local()


@contextmanager
def background_tasks() -> Iterator[None]:
    """Toute tâche enfilée dans ce bloc (par ce thread) est un travail de fond."""
    previous = in_background()
    _BACKGROUND.value = True
    try:
        yield
    finally:
        _BACKGROUND.value = previous


def in_background() -> bool:
    return bool(getattr(_BACKGROUND, "value", False))


def _task_placement(label: str) -> tuple[int, str]:
    """(priorité, domaine d'annulation) d'une tâche, à sa mise en file."""
    priority = _TASK_PRIORITY.get(label, 6)
    if in_background():
        return priority + _BACKGROUND_PRIORITY_OFFSET, _BACKGROUND_DOMAIN
    return priority, _task_domain(label)


_LLM_QUEUE: queue.PriorityQueue = queue.PriorityQueue()
_QUEUE_COUNTER = itertools.count()
# Fin de la dernière tâche du worker (horloge monotone) : `llm_idle_for`.
_LAST_TASK_DONE = time.monotonic()
_RAW_LATEX_OUTSIDE_MATH_RE = re.compile(
    r"\\[A-Za-z]+|(?<![\w$])[A-Za-z][A-Za-z0-9]*\s*[_^]\s*(?:\{[^}\n]{1,80}\}|[A-Za-z0-9]+)"
)
_ORPHAN_SCRIPT_OUTSIDE_MATH_RE = re.compile(r"(?<![$\\\w])[_^]\s*(?:\{[^}\n]{1,120}\}|[A-Za-z0-9]+)")
_EMPTY_SQRT_RE = re.compile(r"\\+sqrt\s*\{\s*\}")

# Token incrémenté à chaque cancel_pending_generations() — les tâches capturant
# un token obsolète ne sont pas lancées : leur `on_error` reçoit
# CANCELLED_MESSAGE, pour qu'un appelant qui attend (pont synchrone) soit
# libéré tout de suite et qu'un travail de fond puisse se remettre en file.
# Un token par domaine (`_task_placement`) : « default » (lecteur, quiz,
# brainstorming…), « lang » (module langue), « background » (travail de fond).
_generation_tokens: dict[str, int] = {"default": 0, "lang": 0, _BACKGROUND_DOMAIN: 0}


def _domain_token(domain: str) -> int:
    return _generation_tokens.get(domain, 0)


class GenerationCancelled(RuntimeError):
    """La génération EN VOL a été coupée par `cancel_pending_generations()`.

    Distincte d'une panne : `_generate_json` ne la rejoue pas (rejouer
    relancerait chez Ollama exactement le travail qu'on vient d'interrompre)."""


class ModelOutOfMemory(RuntimeError):
    """Ollama refuse de charger le modèle : pas assez de mémoire (RAM ou VRAM).

    Message déjà traduit et lisible par l'étudiant — le lecteur l'affiche tel
    quel. `_generate_json` ne la rejoue pas : la mémoire ne se libère pas en
    une seconde, et chaque tentative refait charger 10 Go pour rien."""


# Ce qu'Ollama écrit quand le modèle ne tient pas : « model requires more
# system memory (10.2 GiB) than is available (6.1 GiB) », ou l'erreur CUDA /
# Metal remontée par le runner (« out of memory »).
_OOM_RE = re.compile(r"requires more system memory|out of memory|insufficient memory", re.IGNORECASE)
_OOM_SIZES_RE = re.compile(r"\(([\d.]+\s*[GM]iB)\)\D+\(([\d.]+\s*[GM]iB)\)")

# Un appel AVEC image qui échoue est rejoué sans image, quelle qu'en soit la
# cause. Le journal, lui, doit dire laquelle : « Ollama a refusé les images »
# s'écrivait aussi quand c'était le modèle qui bégayait (Ollama interrompt une
# génération qui répète en boucle le même jeton).
_REPEAT_LIMIT_RE = re.compile(r"token repeat limit", re.IGNORECASE)
_CONTEXT_OVERFLOW_RE = re.compile(r"exceed\w*_context|context (length|size|window)", re.IGNORECASE)


def _image_retry_reason(exc: Exception) -> str:
    detail = str(exc)
    if _REPEAT_LIMIT_RE.search(detail):
        return "le modèle s'est mis à répéter le même texte, Ollama a interrompu la génération"
    if _CONTEXT_OVERFLOW_RE.search(detail):
        return "l'image ne tient pas dans le contexte du modèle"
    return f"erreur d'Ollama ({detail})"


# Tâches où l'étudiant a posé une question à Clikoda et attend SA réponse. Le
# repli local y fabrique une réponse générique : sur une panne de mémoire, elle
# cacherait la seule information utile — cet ordinateur ne peut pas faire
# tourner le modèle. Ailleurs (fiche, intervention), le repli silencieux reste
# le bon comportement, comme quand Ollama est éteint.
_OOM_EXPLAINED_TASKS = frozenset({"assistant_answer", "rephrasing"})


def _raise_if_out_of_memory(detail: str, model: str = "") -> None:
    if not _OOM_RE.search(detail or ""):
        return
    # Ce que CE modèle demande à la machine (config/settings.LLM_MODELS) : le
    # message disait « environ 16 Go » quel que soit le modèle — faux pour le
    # palier minuscule (4) comme pour un 31b (32).
    from services.llm_models import profile

    ram = f"{profile(model or _active_model()).min_ram_gb:g}"
    sizes = _OOM_SIZES_RE.search(detail)
    if sizes:
        message = t("llm.error.memory", required=sizes.group(1), available=sizes.group(2),
                    model=model or _active_model(), ram=ram)
    else:
        message = t("llm.error.memory_generic", model=model or _active_model(), ram=ram)
    logger.error("Ollama : mémoire insuffisante pour le modèle (%s)", detail[:200])
    raise ModelOutOfMemory(message)


# Message passé à `on_error` quand une tâche est annulée. Les callbacks ne
# reçoivent qu'une chaîne : c'est elle qui permet à un appelant de fond (fiche
# de document) de distinguer « on m'a coupé » de « Ollama a échoué » et de se
# remettre en file plutôt que de se déclarer en échec.
CANCELLED_MESSAGE = "génération annulée"


def is_cancelled_error(message) -> bool:
    return str(message) == CANCELLED_MESSAGE


# Message passé à `on_error` quand une tâche de FOND est refusée parce que le
# mode économe est actif (config/settings.OLLAMA_BACKGROUND_TASKS). Comme
# l'annulation, ce n'est PAS un échec d'écriture : un épisode de langue reste en
# attente sans s'approcher de la mention Pro (services/lang_episodes).
SUSPENDED_MESSAGE = "travail de fond suspendu (mode économe)"


def is_suspended_error(message) -> bool:
    return str(message) == SUSPENDED_MESSAGE


def background_suspended(label: str) -> bool:
    """Cette tâche est-elle suspendue en ce moment ? Vrai pour une tâche de fond
    quand le mode économe est actif. La règle vit ICI, à côté de la porte de la
    file qui l'applique ; un service ne la lit que pour ne pas lancer un travail
    voué à être refusé (services/lang_episodes.relaunch_pending)."""
    if label not in OLLAMA_BACKGROUND_TASKS:
        return False
    from services.llm_models import economy

    return economy()


# Connexion HTTP de la génération en vol — il n'y a qu'un worker, donc au plus
# une. Le token ci-dessus ne fait qu'IGNORER le résultat d'une tâche déjà
# partie : Ollama, lui, continuait de générer jusqu'au bout, GPU occupé, et la
# première réponse du document suivant attendait derrière. Couper la socket
# est le seul signal qu'Ollama écoute : il abandonne la génération dès que le
# client raccroche.
_INFLIGHT_LOCK = threading.Lock()
_inflight: dict = {"conn": None, "cancelled": False, "domain": "default"}


def cancel_pending_generations(domain: str = "default") -> None:
    """Invalide les tâches LLM en attente du domaine ET coupe celle en vol si
    elle en fait partie.

    Les appelants historiques (fermeture du lecteur, fin de session PDF)
    passent par le domaine par défaut : ils ne touchent plus à la génération
    d'un épisode de langue, qui avait perdu son travail à chaque fois (G18),
    ni au travail de fond (`background_tasks`)."""
    token = _generation_tokens[domain] = _generation_tokens.get(domain, 0) + 1
    _abort_inflight_generation(domain)
    logger.info("Génération LLM annulée (domaine=%s, token=%s)", domain, token)


def cancel_all_generations() -> None:
    """Toutes les tâches, de tous les domaines : la base vient d'être remplacée
    (restauration, « Tout effacer », services/data_export), et chacune portait
    sur l'ancienne."""
    for domain in list(_generation_tokens):
        cancel_pending_generations(domain)


def _abort_inflight_generation(domain: str = "default") -> None:
    with _INFLIGHT_LOCK:
        conn = _inflight["conn"]
        if conn is None or _inflight.get("domain", "default") != domain:
            return
        _inflight["cancelled"] = True
    # `shutdown` réveille le `recv` bloqué dans l'autre thread. Surtout pas
    # `conn.close()` ici : il remet `conn.sock` à None, et si l'annulation tombe
    # entre `connect()` et `request()`, `http.client` (auto_open) se RECONNECTE
    # et envoie la requête quand même — l'appel reste bloqué jusqu'au timeout
    # (vu en CI Windows). La socket coupée fait échouer envoi comme lecture ;
    # c'est l'appelant qui ferme la connexion (`finally`). Si la socket n'existe
    # pas encore, le drapeau posé ci-dessus est relu juste après `connect()`.
    sock = getattr(conn, "sock", None)
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        # Winsock ne réveille PAS de façon fiable un `recv` déjà bloqué sur un
        # simple `shutdown` : le thread reste collé jusqu'au timeout socket (CI
        # Windows, test_cancel_cuts_the_inflight_call_immediately). Là-bas, seul
        # `closesocket()` fait échouer tout de suite le `select()` en cours.
        #
        # Or `sock.close()` NE FERME RIEN ici : `getresponse()` a ouvert un
        # `makefile()` sur la socket, donc `_io_refs > 0`, et `socket.close()`
        # se contente alors de marquer l'objet fermé (cf. Lib/socket.py) — le
        # descripteur reste ouvert et le thread attend le timeout quand même.
        # `detach()` + `socket.close(fd)` ferment le descripteur lui-même.
        # On ne touche pas à `conn` : `conn.sock` garde l'objet socket (vidé),
        # donc l'`auto_open` d'`http.client` ne se reconnecte pas, et le
        # `finally` de l'appelant peut refermer `conn` sans effet.
        try:
            fd = sock.detach()
        except OSError:
            fd = -1
        if fd != -1:
            try:
                socket.close(fd)
            except OSError:
                pass


def _inflight_was_cancelled(conn) -> bool:
    with _INFLIGHT_LOCK:
        return _inflight["conn"] is conn and bool(_inflight["cancelled"])


# ── Mesures réelles des appels (G19) ─────────────────────────────────────────
# Ollama renvoie avec chaque réponse ce qu'elle a coûté : tokens lus et écrits,
# temps de chargement du modèle (le « à froid »), temps de lecture du prompt et
# de génération. Ces nombres n'étaient jamais gardés : les budgets de
# config.settings sont des PLAFONDS calculés, pas des mesures. Chaque appel est
# désormais journalisé ; une tâche qui veut ses mesures (génération d'un
# épisode : `generation_json`) les reçoit via `on_metrics`. La collecte est
# locale au thread du worker — il n'y en a qu'un.
_CALL_METRICS = threading.local()


def _ns_to_s(value) -> float | None:
    try:
        return round(float(value) / 1e9, 3) if value is not None else None
    except (TypeError, ValueError):
        return None


def _record_call_metrics(task: str, data: dict, wall_s: float) -> None:
    metrics = {
        "task": task or "?",
        "wall_s": round(wall_s, 3),
        "load_s": _ns_to_s(data.get("load_duration")),
        "prompt_eval_s": _ns_to_s(data.get("prompt_eval_duration")),
        "eval_s": _ns_to_s(data.get("eval_duration")),
        "prompt_tokens": data.get("prompt_eval_count"),
        "output_tokens": data.get("eval_count"),
        "done_reason": data.get("done_reason"),
    }
    logger.info(
        "Appel LLM %s : %.1f s (chargement %s s), %s tokens lus, %s écrits",
        metrics["task"], wall_s, metrics["load_s"], metrics["prompt_tokens"], metrics["output_tokens"],
    )
    sink = getattr(_CALL_METRICS, "value", None)
    if isinstance(sink, list):
        sink.append(metrics)


def _flush_call_metrics(on_metrics) -> None:
    sink = getattr(_CALL_METRICS, "value", None)
    _CALL_METRICS.value = None
    if on_metrics is None:
        return
    try:
        on_metrics(list(sink or []))
    except Exception:  # pragma: no cover - l'observabilité ne casse jamais une tâche
        logger.debug("on_metrics a échoué", exc_info=True)


class CallerSlot:
    """Canal ténu entre un appelant synchrone et la tâche qu'il vient d'enfiler.

    `services/llm_bridge.run_llm_sync` ouvre un slot AVANT d'appeler la fonction
    `*_async` ; celle-ci, qui s'exécute dans le même thread, y publie le budget
    de sa tâche et y lit de quoi savoir si l'appelant a renoncé.

    Trois problèmes en un seul objet :
      * `timeout_s` — l'attente synchrone reprend le budget RÉEL de la tâche au
        lieu d'un nombre saisi à la main qui contredisait le timeout socket ;
      * `abandon` — sur timeout, l'appelant lève le drapeau et le worker jette
        la tâche au lieu de la lancer. Il n'y a qu'UN worker LLM : sans ça, un
        travail dont plus personne ne veut le résultat bloque toute la file ;
      * `started` — levé par le worker quand la tâche sort de la file (ou par
        l'appelant quand elle se termine sans y passer) : un appelant de fond
        fait partir le budget de là, pas de la mise en file.
    """

    __slots__ = ("abandon", "on_start", "started", "timeout_s")

    def __init__(self) -> None:
        self.abandon = threading.Event()
        self.started = threading.Event()
        self.timeout_s: float | None = None
        # Appelé (thread du worker) quand la tâche sort de la file, avec son
        # budget recalculé : le lecteur republie alors son « au plus ~N min »
        # (server/routers/reading.py). Une erreur n'y touche jamais la tâche.
        self.on_start: Callable[[float], None] | None = None


_caller_slot = threading.local()


def open_caller_slot() -> CallerSlot:
    """Ouvre un slot pour le thread courant (appelé par run_llm_sync)."""
    slot = CallerSlot()
    _caller_slot.value = slot
    return slot


def close_caller_slot() -> None:
    """Referme le slot : une tâche enfilée hors run_llm_sync n'en hérite pas."""
    _caller_slot.value = None


def _current_caller_slot() -> "CallerSlot | None":
    return getattr(_caller_slot, "value", None)


# Langue de la consigne système pour la tâche en cours sur le worker. Par
# défaut celle de l'interface (build_system_prompt) ; une tâche du feuilleton
# impose celle du profil (`explain_lang`), qui peut différer : la consigne
# système et le prompt ne doivent pas demander deux langues différentes.
_SYSTEM_LANG = threading.local()


def _task_system_lang() -> str | None:
    return getattr(_SYSTEM_LANG, "value", None)


# Échéance (horloge monotone) de la tâche en cours sur le worker : celle que son
# appelant attend. `_call_ollama_http` borne chaque tentative au temps restant —
# sans quoi une réparation lancée tard, ou une tentative dont le budget vient
# d'être étiré (llm/throughput), travaillait encore pour un appelant parti et
# bloquait le worker unique.
_TASK_DEADLINE = threading.local()
# Domaine d'annulation de la tâche en cours sur le worker (`_task_placement`) :
# celui que la génération en vol déclare (`_inflight`). Il ne se déduit pas du
# label — un bilan de séance est du lecteur, ou du fond (`background_tasks`).
_TASK_DOMAIN = threading.local()


def _start_task_clock(label: str, slot: "CallerSlot | None") -> None:
    """La tâche sort de la file : son budget part de maintenant.

    Calculé ici et non à la mise en file : le débit mesuré a pu changer
    entre-temps (calibrage du démarrage, expiration d'une tâche précédente —
    llm/throughput). L'appelant synchrone relit ce budget
    (`llm_bridge.run_llm_sync`) et le worker ne le dépasse pas
    (`_TASK_DEADLINE`) : un seul nombre pour les deux."""
    wall_s = task_wall_timeout_s(label)
    _TASK_DEADLINE.value = time.monotonic() + wall_s
    if slot is not None:
        slot.timeout_s = wall_s  # avant `started` : un appelant de fond le lit dès ce signal
        slot.started.set()
        if slot.on_start is not None:
            try:
                slot.on_start(wall_s)
            except Exception:  # pragma: no cover - une annonce ne casse pas une génération
                logger.debug("on_start a échoué (%s)", label, exc_info=True)


def _queue_worker() -> None:
    global _LAST_TASK_DONE
    while True:
        _priority, _seq, fn = _LLM_QUEUE.get()
        try:
            fn()
        except Exception as exc:
            logger.error("LLM queue worker erreur inattendue: %s", exc)
        finally:
            # L'échéance d'une tâche ne doit jamais borner la suivante.
            _TASK_DEADLINE.value = None
            _TASK_DOMAIN.value = None
            _LAST_TASK_DONE = time.monotonic()
            _LLM_QUEUE.task_done()


def on_llm_worker() -> bool:
    """Le thread courant est-il le worker LLM ? Les rappels des tâches y
    tournent : ils ne doivent jamais attendre une autre tâche
    (`services/llm_bridge.run_llm_sync`), qui ne partirait qu'après eux."""
    return threading.current_thread() is _worker_thread


def llm_idle_for() -> float | None:
    """Secondes écoulées depuis la fin de la dernière tâche LLM, ou None si une
    tâche est en file ou en cours.

    Lu par l'arrêt automatique du mode navigateur (services/lifecycle) : on
    n'arrête pas le serveur pendant que Clikoda travaille. `unfinished_tasks`
    compte les tâches mises en file et pas encore terminées (`task_done`)."""
    with _LLM_QUEUE.mutex:
        busy = _LLM_QUEUE.unfinished_tasks > 0
    return None if busy else time.monotonic() - _LAST_TASK_DONE


_worker_thread = threading.Thread(target=_queue_worker, daemon=True, name="llm-queue-worker")
_worker_thread.start()


class ForeignListener(ConnectionError):
    """Le port d'Ollama est tenu par un AUTRE compte de la machine (B4, Linux).

    127.0.0.1 est partagé par tous les comptes : un programme d'un autre compte
    qui tient 11434 recevrait les pages, les images et les réponses de l'élève,
    et répondrait à la place du modèle. Rien n'est envoyé : la connexion est
    fermée juste après son ouverture, avant la moindre requête."""


_warned_foreign = False


class _OwnedHTTPConnection(http.client.HTTPConnection):
    """Connexion à Ollama qui vérifie, sitôt ouverte, à quel compte appartient
    la socket qui l'a acceptée (`utils/loopback_owner`). Ailleurs que sous
    Linux, ou si le noyau ne permet pas de le savoir, elle s'efface."""

    def connect(self) -> None:
        super().connect()
        try:
            client_end = self.sock.getsockname()[:2]
            server_end = self.sock.getpeername()[:2]
        except OSError:
            return
        if loopback_owner.server_is_trusted(client_end, server_end) is False:
            self.sock.close()
            self.sock = None
            global _warned_foreign
            if not _warned_foreign:
                _warned_foreign = True
                logger.warning(
                    "Le port %s d'Ollama appartient à un autre compte de cet ordinateur : rien ne lui est envoyé.",
                    server_end[1],
                )
            raise ForeignListener(t("llm.error.foreign_account"))


class _OwnedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_OwnedHTTPConnection, req)


# Ollama est LOCAL : jamais par un proxy. `urlopen` applique celui du système
# (réglages réseau macOS/Windows, variables `http_proxy`) même à 127.0.0.1, que
# les exceptions par défaut n'excluent pas : derrière le proxy d'un réseau
# d'école, Clikoda passait pour éteinte. (`_call_ollama_http` passe par
# `http.client`, qui ignore les proxys.) Toute connexion vérifie son
# destinataire (`_OwnedHTTPConnection`), celles de `_call_ollama_http` aussi.
_LOCAL_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}), _OwnedHTTPHandler())


def is_ollama_available() -> bool:
    try:
        url = OLLAMA_URL.replace("/api/generate", "/api/tags")
        req = urllib.request.Request(url, method="GET")
        with _LOCAL_HTTP.open(req, timeout=3):
            return True
    except Exception:
        return False


def list_models() -> list[dict] | None:
    """Modèles qu'Ollama a en magasin (`/api/tags`) : `name`, `size` (octets),
    `details.parameter_size`.

    `None` quand Ollama n'a pas répondu — c'est une information DIFFÉRENTE d'une
    liste vide (Ollama tourne, aucun modèle tiré), et l'écran de réglages dit
    deux phrases différentes pour les deux. Passe par `_LOCAL_HTTP`, l'opener
    sans proxy : derrière le proxy d'un réseau d'école, Clikoda passait pour
    éteinte (cf. `test_ollama_is_reached_without_the_system_proxy`)."""
    try:
        url = OLLAMA_URL.replace("/api/generate", "/api/tags")
        with _LOCAL_HTTP.open(urllib.request.Request(url, method="GET"), timeout=3) as resp:
            models = json.loads(resp.read()).get("models") or []
    except Exception:
        return None
    return [m for m in models if isinstance(m, dict)]


def _model_installed(model: str) -> bool:
    """Vrai si Ollama liste `model` (`gemma4:e4b`, ou `x` pour `x:latest`)."""
    names = {str(m.get("name") or "") for m in list_models() or []}
    return model in names or f"{model}:latest" in names


def _active_model() -> str:
    """Modèle à utiliser quand l'appelant n'en impose pas.

    Import tardif : « quel modèle ? » est une politique qui lit une préférence
    en base (`services/llm_models`), et ce module-ci est la couche transport. Le
    cycle se ferme ICI, dans un corps de fonction — à ne pas « nettoyer » en
    import de module."""
    from services.llm_models import active

    return active()


# Texte neutre, assez long pour que la lecture du prompt soit mesurable
# (`throughput._MIN_PROMPT_TOKENS`) ; la sortie est jetée.
_CALIBRATION_PROMPT = (
    "Voici un paragraphe extrait d'un manuel de méthodologie.\n\n"
    "Apprendre ne consiste pas à relire un cours jusqu'à ce qu'il paraisse familier. "
    "La familiarité donne l'illusion de la maîtrise : on reconnaît les phrases, on croit "
    "les comprendre, et l'on découvre le jour de l'examen qu'on ne sait pas les reconstruire. "
    "Les recherches en psychologie cognitive montrent que la récupération active — se poser "
    "des questions, expliquer une notion sans regarder ses notes, refaire un exercice de "
    "mémoire — consolide bien davantage les connaissances que la relecture passive. "
    "L'espacement des révisions renforce encore cet effet : revoir une notion le lendemain, "
    "puis une semaine plus tard, puis un mois après, coûte moins de temps au total qu'une "
    "longue séance unique, et laisse une trace bien plus durable. Enfin, mélanger les types "
    "de problèmes oblige à choisir la bonne méthode à chaque fois, ce qui est précisément "
    "la compétence évaluée le jour de l'épreuve.\n\n"
    "Résume ce paragraphe en quatre phrases simples."
)


def calibrate_throughput() -> None:
    """Mesure le débit de Clikoda sur CETTE machine, une fois par lancement.

    Sans elle, une machine lente découvrait sa lenteur en perdant sa première
    vraie génération (une génération expirée ne renvoie aucune durée). Un appel
    court, en tête de file, alimente `llm/throughput` avant toute tâche réelle —
    et charge le modèle en mémoire, ce que la première question aurait payé de
    toute façon. Best-effort : Ollama éteint ou modèle absent, rien ne se passe,
    mais les deux raisons sont DISTINGUABLES dans le journal — ce sont celles
    que l'écran de réglages affiche, elles doivent être lisibles aussi ici.
    Bloque le temps d'une requête HTTP locale : à lancer hors du chemin de
    démarrage (thread)."""
    from services.llm_models import status

    state = status()
    model = state["model"]
    if not state["ollama_up"]:
        logger.info("Calibrage du débit impossible : Ollama ne répond pas (127.0.0.1:11434).")
        return
    if not state["available"]:
        logger.info("Calibrage du débit impossible : modèle %s absent — `ollama pull %s`.", model, model)
        return

    def _run() -> None:
        # Un début propre à ce lancement : relancé avant la fin du `keep_alive`,
        # le même prompt serait servi par le cache de préfixe d'Ollama, et la
        # lecture paraîtrait huit fois plus rapide qu'elle ne l'est (llm/throughput).
        # Pas `time.time_ns()` : sous Windows deux appels rapprochés (~15 ms)
        # renvoient la même valeur.
        prompt = f"[{uuid.uuid4().hex}]\n{_CALIBRATION_PROMPT}"
        try:
            _call_ollama(
                prompt, model,
                options=task_options("calibration"), format_json=False, task="calibration",
            )
        except GenerationCancelled:
            return
        except Exception as exc:
            logger.info("Calibrage du débit de Clikoda impossible : %s", exc)
            return
        logger.info("Débit de Clikoda sur cette machine : %s", throughput.snapshot(model))
        # Reste-t-il assez fluide pour le choix automatique ? Import tardif : la
        # politique vit dans services/llm_models (cf. les cycles en tête du module).
        from services.llm_models import judge_fluency

        judge_fluency(model)

    _LLM_QUEUE.put((_TASK_PRIORITY["calibration"], next(_QUEUE_COUNTER), _run))


def unload_model(model: str) -> None:
    """Décharge `model` de la mémoire d'Ollama (`keep_alive: 0`), sans attendre
    son délai d'inactivité.

    Appelé quand le choix automatique quitte un modèle trop lent pour un autre :
    sur 16 Go, gemma4:12b et gemma4:e4b ne tiennent pas ensemble, et le second se
    chargerait en faisant swapper le premier. Best-effort, local (127.0.0.1, sans
    proxy) et court : un échec laisse Ollama décharger le modèle à l'expiration
    de son `keep_alive`."""
    payload = json.dumps({"model": model, "keep_alive": 0}).encode()
    req = urllib.request.Request(
        OLLAMA_URL, data=payload, method="POST", headers={"Content-Type": "application/json"},
    )
    try:
        with _LOCAL_HTTP.open(req, timeout=5) as resp:
            resp.read()
        logger.info("Modèle %s déchargé de la mémoire d'Ollama", model)
    except Exception as exc:
        logger.info("Déchargement de %s ignoré : %s", model, exc)


def embed_texts(texts: list[str], model: str = OLLAMA_EMBED_MODEL) -> list[list[float]]:
    """Vecteurs d'embedding d'une liste de textes (Ollama `/api/embed`), dans
    l'ordre. Synchrone et HORS de la file `_LLM_QUEUE` : celle-ci sérialise les
    générations (longues, lourdes) ; un embedding est une passe avant de
    quelques dizaines de ms sur un petit modèle, et l'indexation de fond d'un
    document ne doit pas attendre la fin d'une réponse de Clikoda — ni l'inverse.
    Lève RuntimeError si Ollama ou le modèle sont indisponibles : l'appelant
    (services/pdf_rag) dégrade vers la recherche lexicale."""
    if not texts:
        return []
    payload = json.dumps({
        "model": model,
        "input": list(texts),
        "truncate": True,
        "keep_alive": keep_alive(),
    }).encode()
    req = urllib.request.Request(
        OLLAMA_EMBED_URL, data=payload, method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with _LOCAL_HTTP.open(req, timeout=OLLAMA_EMBED_TIMEOUT) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        raise RuntimeError(f"Ollama embed HTTP {exc.code}: {detail}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Ollama embed indisponible: {exc}") from exc
    vectors = data.get("embeddings")
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise RuntimeError("Ollama embed: réponse sans embeddings")
    return vectors


def generate_question_async(
    context: dict,
    on_success,
    on_error,
    model: str = "",
) -> None:
    with page_image_attached(bool(context.get("image_paths"))):
        prompt = build_question_prompt(
            paragraph=context.get("paragraph") or context.get("text") or "",
            chapter_title=context.get("chapter_title", ""),
            doc_title=context.get("doc_title", ""),
            metacog_profile=context.get("metacog_profile") or {},
            history=context.get("history") or [],
            session_gauges=context.get("session_gauges") or {},
            recent_question_types=context.get("recent_question_types") or [],
            preferred_question_type=context.get("preferred_question_type"),
            source_block_id=context.get("source_block_id"),
            has_existing_question=bool(context.get("has_existing_question", False)),
            standalone=bool(context.get("standalone", False)),
            past_struggles=context.get("past_struggles") or [],
            user_highlights=context.get("user_highlights") or [],
            selected_snippets=context.get("selected_snippets") or [],
        )
    return _run_json_async(
        "question",
        prompt,
        parse_question,
        on_success,
        on_error,
        model,
        image_paths=context.get("image_paths") or [],
    )


def evaluate_answer_async(
    context: dict,
    on_success,
    on_error,
    model: str = "",
) -> None:
    with page_image_attached(bool(context.get("image_paths"))):
        prompt = build_evaluation_prompt(
            question=context.get("question") or {},
            user_answer=context.get("user_answer") or context.get("answer_text") or "",
            paragraph=context.get("paragraph") or "",
            metacog_profile=context.get("metacog_profile") or {},
            history=context.get("history") or [],
            past_struggles=context.get("past_struggles") or [],
            objective_verdict=context.get("objective_verdict") or "",
        )
    return _run_json_async(
        "evaluation",
        prompt,
        parse_evaluation,
        on_success,
        on_error,
        model,
        image_paths=context.get("image_paths") or [],
    )


def answer_user_question_async(
    context: dict,
    on_success,
    on_error,
    model: str = "",
) -> None:
    """Question libre posée à la bulle assistant (contexte = snapshot de page)."""
    with page_image_attached(bool(context.get("image_paths"))):
        prompt = build_assistant_answer_prompt(
            page_text=context.get("page_text") or context.get("paragraph") or "",
            user_question=context.get("user_question") or "",
            doc_title=context.get("doc_title", ""),
            chapter_title=context.get("chapter_title", ""),
            page_number=context.get("page_number"),
            metacog_profile=context.get("metacog_profile") or {},
            session_gauges=context.get("session_gauges") or {},
            recent_exchanges=context.get("recent_exchanges") or [],
            related_flashcards=context.get("related_flashcards") or [],
            selected_snippets=context.get("selected_snippets") or [],
            user_highlights=context.get("user_highlights") or [],
            retrieved_passages=context.get("retrieved_passages") or [],
            whole_document_search=bool(context.get("whole_document_search")),
            previous_turn=context.get("previous_turn"),
        )
    return _run_json_async(
        "assistant_answer",
        prompt,
        parse_follow_up,
        on_success,
        on_error,
        model,
        image_paths=context.get("image_paths") or [],
    )


def decide_intervention_async(
    context: dict,
    on_success,
    on_error,
    model: str = "",
) -> None:
    """Décision d'intervention autonome de l'assistant pendant la lecture."""
    prompt = build_intervention_prompt(context)
    return _run_json_async(
        "assistant_intervention",
        prompt,
        parse_intervention,
        on_success,
        on_error,
        model,
    )


def generate_rephrasing_async(
    context: dict,
    on_success,
    on_error,
    model: str = "",
) -> None:
    with page_image_attached(bool(context.get("image_paths"))):
        prompt = build_rephrasing_prompt(
            paragraph=context.get("paragraph") or "",
            attempt_count=int(context.get("attempt_count") or 0),
        )
    return _run_json_async(
        "rephrasing",
        prompt,
        parse_rephrasing,
        on_success,
        on_error,
        model,
        image_paths=context.get("image_paths") or [],
    )


def generate_quiz_session_analysis_async(
    context: dict,
    on_success,
    on_error,
    model: str = "",
) -> None:
    prompt = build_quiz_session_analysis_prompt(
        answers_history=context.get("answers_history") or [],
        session=context.get("session") or {},
        courses_to_review=context.get("courses_to_review") or [],
        subject_profiles=context.get("subject_profiles") or [],
    )
    return _run_json_async("quiz_analysis", prompt, parse_quiz_session_analysis, on_success, on_error, model)


def generate_quiz_distractors_async(
    context: dict,
    on_success,
    on_error,
    model: str = "",
) -> None:
    """Génère en un seul appel 3 distracteurs par question pour une session de QCM."""
    prompt = build_quiz_distractors_prompt(context.get("items") or [])
    return _run_json_async("quiz_distractors", prompt, parse_quiz_distractors, on_success, on_error, model)


def generate_session_summary_async(
    context: dict,
    on_success,
    on_error,
    model: str = "",
) -> None:
    session_data = context.get("session_data") or {}
    profile = context.get("metacog_profile") or session_data.get("profile") or {}
    session_gauges = session_data.get("gauges") or session_data.get("session_score") or {}
    prompt = build_session_summary_prompt(
        session_data=session_data,
        metacog_profile=profile,
        session_gauges=session_gauges,
    )
    return _run_json_async("session_summary", prompt, parse_session_summary, on_success, on_error, model)


def analyze_meta_cognition_answers_async(
    context: dict,
    on_success,
    on_error,
    model: str = "",
) -> None:
    prompt = build_meta_cognition_analysis_prompt(
        questions=context.get("questions") or [],
        answers=context.get("answers") or [],
        session_context=context.get("session_context") or {},
        user_profile=context.get("user_profile") or {},
    )
    return _run_json_async("meta_cognition_analysis", prompt, parse_meta_cognition_analysis, on_success, on_error, model)


def generate_profile_analysis_async(
    context: dict,
    on_success,
    on_error,
    model: str = "",
) -> None:
    """Analyse générale (évolutive) de l'apprenant, affichée sur la page profil."""
    prompt = build_profile_analysis_prompt(
        profile=context.get("profile") or {},
        criteria_trends=context.get("criteria_trends") or {},
        sessions_count=int(context.get("sessions_count") or 0),
        session_metrics=context.get("session_metrics") or {},
        session_gauges=context.get("session_gauges") or {},
        reflections=context.get("reflections") or [],
        previous_analysis=context.get("previous_analysis") or "",
    )
    return _run_json_async("profile_analysis", prompt, parse_profile_analysis, on_success, on_error, model)


def make_standalone_flashcard_async(
    context: dict,
    on_success,
    on_error,
    model: str = "",
) -> None:
    """Réécrit un échange (recto/verso bruts) en flashcard autoportante."""
    prompt = build_flashcard_prompt(
        front=context.get("front") or "",
        back=context.get("back") or "",
        paragraph=context.get("paragraph") or "",
    )
    return _run_json_async("flashcard_standalone", prompt, parse_flashcard, on_success, on_error, model)


def generate_intensive_questions_async(
    context: dict, on_success, on_error, model: str = "", *, label: str = "intensive_questions"
) -> None:
    """Les questions d'une page en Intensif, une par unité, en un seul appel (lot G).
    `label` : `intensive_prefetch` quand la page se prépare en fond."""
    prompt = build_intensive_questions_prompt(
        units=context.get("units") or [],
        doc_title=context.get("doc_title") or "",
    )
    return _run_json_async(label, prompt, parse_intensive_questions, on_success, on_error, model)


def make_selection_flashcards_async(context: dict, on_success, on_error, model: str = "") -> None:
    """Une à trois flashcards sur un passage sélectionné dans le lecteur (B8)."""
    prompt = build_selection_flashcards_prompt(
        quote=context.get("quote") or "",
        doc_title=context.get("doc_title") or "",
    )
    return _run_json_async(
        "flashcard_selection", prompt, parse_selection_flashcards, on_success, on_error, model
    )


def check_flashcard_async(context: dict, on_success, on_error, model: str = "") -> None:
    """Relit une flashcard existante : juste, claire, autoportante ? Propose
    une version corrigée sinon (services/flashcard_check)."""
    prompt = build_flashcard_check_prompt(
        front=context.get("front") or "",
        back=context.get("back") or "",
    )
    return _run_json_async("flashcard_check", prompt, parse_flashcard_check, on_success, on_error, model)


def generate_manual_card_lang_async(params: dict, on_success, on_error, model: str = "") -> None:
    """Règles de langue d'une carte écrite à la main : langue, lemme, sens,
    prononciation (services/flashcards.apply_card_language_rules). La langue
    est contrainte au DÉCODAGE (schéma, liste fermée de codes)."""
    from llm.prompts import build_manual_card_lang_prompt
    from llm.schema_json import manual_card_lang_schema, parse_manual_card_lang
    return _run_json_async(
        "flashcard_lang_rules", build_manual_card_lang_prompt(params), parse_manual_card_lang,
        on_success, on_error, model,
        system_lang=params.get("explain_lang"),
        json_schema=manual_card_lang_schema(params.get("languages") or ()),
    )


def generate_chapter_summary_async(
    context: dict,
    on_success,
    on_error,
    model: str = "",
) -> None:
    prompt = build_chapter_summary_prompt(
        chapter_title=context.get("chapter_title", ""),
        paragraphs_summary=context.get("paragraphs_summary") or [],
        metacog_profile=context.get("metacog_profile") or {},
    )
    return _run_json_async("chapter_summary", prompt, parse_chapter_summary, on_success, on_error, model,
                           fallback_context=context)


def generate_document_digest_async(
    doc_title: str,
    excerpt: str,
    on_success,
    on_error,
    model: str = "",
) -> None:
    prompt = build_document_digest_prompt(doc_title, excerpt)
    return _run_json_async(
        "document_digest",
        prompt,
        parse_document_digest,
        on_success,
        on_error,
        model,
    )


def generate_curiosity_hook_async(
    doc_title: str,
    chapter_title: str,
    subchapter_title: str,
    chapter_excerpt: str,
    profile: dict | None,
    on_success,
    on_error,
    model: str = "",
) -> None:
    prompt = build_curiosity_hook_prompt(
        doc_title=doc_title,
        chapter_title=chapter_title,
        subchapter_title=subchapter_title,
        chapter_excerpt=chapter_excerpt,
        profile=profile or {},
    )
    # La signature est positionnelle (des chaînes) : le dict du repli est
    # construit ici, donc aucune signature publique ne change.
    return _run_json_async("curiosity_hook", prompt, parse_curiosity_hook, on_success, on_error, model,
                           fallback_context={"chapter_title": chapter_title,
                                             "subchapter_title": subchapter_title})


def _split_paragraph_for_llm(text: str, max_chars: int = _CHUNK_MAX_CHARS) -> list[str]:
    """Découpe un texte long en chunks cohérents sans couper volontairement les blocs."""
    if len(text) <= max_chars:
        return [text]

    chunks = [chunk.strip() for chunk in text.split("\n\n") if chunk.strip()]
    result: list[str] = []
    for chunk in chunks:
        if len(chunk) <= max_chars:
            result.append(chunk)
            continue

        cut = _find_safe_cut_outside_math(chunk, max_chars)
        if cut == -1:
            cut = min(len(chunk), max_chars) - 1
        result.append(chunk[: cut + 1].strip())
        tail = chunk[cut + 1 :].strip()
        if tail:
            result.extend(_split_paragraph_for_llm(tail, max_chars))

    return result or [text[:max_chars]]


def _find_safe_cut_outside_math(text: str, max_chars: int) -> int:
    """Return an inclusive cut index that does not split a delimited math span."""
    if not text:
        return -1

    limit = min(len(text), max(1, int(max_chars)))
    ranges = _math_ranges(text)
    starts = [start for start, _end in ranges]
    for start, end in ranges:
        if start < limit < end:
            limit = min(len(text), end)
            break

    for index in range(limit - 1, 0, -1):
        if text[index] not in ".!?;:":
            continue
        if _index_in_ranges(index, ranges, starts):
            continue
        next_char = text[index + 1] if index + 1 < len(text) else ""
        if not next_char or next_char.isspace():
            return index

    for index in range(limit - 1, 0, -1):
        if text[index].isspace() and not _index_in_ranges(index, ranges, starts):
            return index

    for start, end in ranges:
        if start < max_chars < end:
            return end - 1
    return -1


def _math_ranges(text: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    mode: str | None = None
    start = 0
    index = 0

    while index < len(text):
        if mode is None:
            if text.startswith(r"\(", index):
                mode = r"\)"
                start = index
                index += 2
                continue
            if text.startswith(r"\[", index):
                mode = r"\]"
                start = index
                index += 2
                continue
            if text.startswith("$$", index) and not _is_escaped(text, index):
                mode = "$$"
                start = index
                index += 2
                continue
            if text[index] == "$" and not _is_escaped(text, index):
                mode = "$"
                start = index
                index += 1
                continue
            index += 1
            continue

        if mode in {r"\)", r"\]"}:
            if text.startswith(mode, index):
                ranges.append((start, index + 2))
                mode = None
                index += 2
                continue
        elif mode == "$$":
            if text.startswith("$$", index) and not _is_escaped(text, index):
                ranges.append((start, index + 2))
                mode = None
                index += 2
                continue
        elif mode == "$" and text[index] == "$" and not _is_escaped(text, index):
            ranges.append((start, index + 1))
            mode = None
            index += 1
            continue

        index += 1

    if mode is not None:
        ranges.append((start, len(text)))
    return ranges


def _index_in_ranges(index: int, ranges: list[tuple[int, int]], starts: list[int] | None = None) -> bool:
    """`index` est-il dans une des formules ? Les plages sont disjointes et
    triées : une recherche dichotomique sur leurs débuts (`starts`, calculés une
    fois par texte), pas un parcours de toutes les plages à chaque position (B5)."""
    if starts is None:
        starts = [start for start, _end in ranges]
    position = bisect.bisect_right(starts, index) - 1
    return position >= 0 and index < ranges[position][1]


def _is_escaped(text: str, index: int) -> bool:
    backslashes = 0
    cursor = index - 1
    while cursor >= 0 and text[cursor] == "\\":
        backslashes += 1
        cursor -= 1
    return backslashes % 2 == 1


class _Outcome:
    """Les deux issues d'une tâche : rendues UNE fois, et toujours.

    Le contrat de la file, tenu ici pour TOUTES les tâches (`_enqueue_task`) :
    chaque tâche mise en file finit par exactement un rappel — `on_success`
    (résultat, ou repli local) ou `on_error` (panne, annulation, appelant
    parti, travail de fond suspendu). Le lecteur compte ses générations en vol
    et la politique d'intervention attend sa décision : une tâche jetée sans
    rappel (appelant parti), ou rappelée deux fois (un `on_success` qui levait
    recevait aussi `on_error`), laissait Clikoda muette pour la séance, ou la
    déclarait libre trop tôt. Un rappel qui lève est une erreur de l'appelant :
    journalisée avec sa trace, jamais convertie en second rappel."""

    __slots__ = ("label", "delivered", "_on_success", "_on_error")

    def __init__(self, label: str, on_success, on_error) -> None:
        self.label = label
        self.delivered = False
        self._on_success = on_success
        self._on_error = on_error

    def success(self, result) -> None:
        self._deliver(self._on_success, result)

    def error(self, message) -> None:
        self._deliver(self._on_error, message)

    def _deliver(self, callback, value) -> None:
        if self.delivered:
            return
        self.delivered = True
        try:
            callback(value)
        except Exception:
            logger.exception("Rappel de la tâche LLM %s en échec", self.label)


def _enqueue_task(
    label: str,
    model: str,
    work: Callable[[], object],
    on_success,
    on_error,
    when_suspended: Callable[[], object | None] | None = None,
) -> None:
    """Met une tâche en file : LE chemin de toutes les générations.

    `work()` tourne sur le worker et rend le résultat. `when_suspended()` sert
    une tâche de fond refusée en mode économe : un repli local, ou None pour
    un refus. Priorité et domaine d'annulation : `_task_placement`. Le contrat
    de `_Outcome` vaut pour toute sortie, y compris celle qu'une modification
    future oublierait : une tâche finie sans rappel est rendue comme annulée."""
    priority, domain = _task_placement(label)
    captured_token = _domain_token(domain)
    slot = _current_caller_slot()
    if slot is not None:
        slot.timeout_s = task_wall_timeout_s(label)
    outcome = _Outcome(label, on_success, on_error)

    def _run() -> None:
        _TASK_DOMAIN.value = domain
        try:
            if _domain_token(domain) != captured_token:
                logger.debug("Tâche LLM %s annulée (token obsolète)", label)
                outcome.error(CANCELLED_MESSAGE)
                return
            if slot is not None and slot.abandon.is_set():
                # L'appelant synchrone a renoncé (il a déjà levé) : rien ne part
                # chez Ollama, et le rappel ne trouve plus personne.
                logger.debug("Tâche LLM %s jetée (appelant parti)", label)
                outcome.error(CANCELLED_MESSAGE)
                return
            if background_suspended(label):
                # Vérifié au DÉPART et non à la mise en file : le mode a pu changer
                # pendant l'attente (réglage modifié, autre modèle).
                fallback = when_suspended() if when_suspended is not None else None
                if fallback is not None:
                    logger.info("Tâche de fond %s : mode économe, repli local sans appel au modèle", label)
                    outcome.success(fallback)
                else:
                    logger.info("Tâche de fond %s suspendue : mode économe", label)
                    outcome.error(SUSPENDED_MESSAGE)
                return
            _start_task_clock(label, slot)
            logger.info("Génération LLM %s lancée modèle=%s", label, model or _active_model())
            result = work()
            logger.info("Génération LLM %s terminée", label)
            if _domain_token(domain) != captured_token:
                logger.debug("Résultat LLM %s ignoré (token obsolète)", label)
                outcome.error(CANCELLED_MESSAGE)
                return
            outcome.success(result)
        except GenerationCancelled as exc:
            # Attendu, pas une panne : le lecteur a été fermé pendant la
            # génération. L'appelant est prévenu (un pont synchrone n'attend
            # pas son timeout pour rien), sans ligne d'erreur dans le journal.
            logger.debug("Génération LLM %s interrompue : %s", label, exc)
            outcome.error(CANCELLED_MESSAGE)
        except Exception as exc:
            logger.error("Échec génération LLM %s : %s", label, exc)
            outcome.error(str(exc))
        finally:
            if not outcome.delivered:
                logger.error("Tâche LLM %s finie sans rappel : rendue comme annulée", label)
                outcome.error(CANCELLED_MESSAGE)
            # Rendu par la tâche elle-même, pas seulement par la boucle du
            # worker : jouée sur un autre thread (tests), elle y laissait son
            # domaine, et l'appel suivant s'y déclarait à tort.
            _TASK_DOMAIN.value = None

    _LLM_QUEUE.put((priority, next(_QUEUE_COUNTER), _run))


def _run_json_async(
    label: str,
    prompt: str,
    parser: Parser,
    on_success,
    on_error,
    model: str,
    image_paths: list[str] | None = None,
    on_metrics=None,
    system_lang: str | None = None,
    json_schema: dict | None = None,
    fallback_context: dict | None = None,
) -> None:
    """`on_metrics(list[dict])`, s'il est fourni, reçoit les mesures de CHAQUE
    appel HTTP de la tâche (tentatives et réparations comprises), avant
    `on_success`/`on_error` — cf. `_record_call_metrics`. `system_lang` impose
    la langue de la consigne système (sinon : celle de l'interface).
    `json_schema` contraint le décodage d'Ollama (sorties structurées) au lieu
    du simple mode JSON — cf. `generate_lang_episode_glossary_async`.
    `fallback_context` porte au repli hors-ligne ce que l'appelant SAIT (titre
    du chapitre, éléments lus) : sans lui, le repli réanalysait le prompt qu'il
    venait de construire et y récupérait ses propres mots-bouchons."""
    options = task_options(label)

    def work() -> dict:
        _CALL_METRICS.value = [] if on_metrics is not None else None
        _SYSTEM_LANG.value = system_lang
        try:
            return _generate_json(label, prompt, parser, model=model, retries=3, image_paths=image_paths or [],
                                  options=options, json_schema=json_schema,
                                  fallback_context=fallback_context)
        finally:
            _flush_call_metrics(on_metrics)
            _SYSTEM_LANG.value = None

    _enqueue_task(
        label, model, work, on_success, on_error,
        when_suspended=lambda: _fallback_json_result(label, prompt, parser, "", fallback_context),
    )


def _run_text_async(
    label: str,
    prompt: str,
    on_success,
    on_error,
    model: str,
    image_paths: list[str] | None = None,
) -> None:
    """Comme `_run_json_async` mais pour une sortie TEXTE LIBRE (pas de schéma JSON).

    Utilisé par le brainstorming : la réponse conversationnelle peut être longue et
    contenir du markdown, ce que le mode JSON d'Ollama gère mal. On passe par la même
    file priorisée pour rester sérialisé avec les autres tâches LLM.
    """
    options = task_options(label)

    def work() -> str:
        images = _images_for(model, image_paths)
        try:
            raw = _call_ollama(prompt, model, images=images, options=options, format_json=False, task=label)
        except (GenerationCancelled, ModelOutOfMemory):
            raise
        except Exception as exc:
            if not images:
                raise
            logger.warning("Génération %s avec image échouée : %s — nouvel essai sans image.",
                           label, _image_retry_reason(exc))
            raw = _call_ollama(prompt, model, images=[], options=options, format_json=False, task=label)
        return (raw or "").strip()

    _enqueue_task(label, model, work, on_success, on_error)


def _generate_json(
    label: str,
    prompt: str,
    parser: Parser,
    model: str,
    retries: int = 1,
    image_paths: list[str] | None = None,
    options: dict | None = None,
    json_schema: dict | None = None,
    fallback_context: dict | None = None,
) -> dict:
    attempts = retries + 1
    json_format: bool | dict = json_schema or True
    # Échéance de la tâche ENTIÈRE : on ne rejoue pas au-delà du budget que
    # l'appelant synchrone attend (config.settings.task_wall_timeout_s), sinon
    # les tentatives suivantes travaillent pour un destinataire déjà parti.
    # Sur le worker, c'est l'échéance posée au départ de la tâche (la même que
    # celle publiée à l'appelant) ; appelée directement, on la calcule.
    deadline = getattr(_TASK_DEADLINE, "value", None) or time.monotonic() + task_wall_timeout_s(label)
    last_raw = ""
    last_error: Exception | None = None
    images = _images_for(model, image_paths)
    current_prompt = prompt
    for attempt in range(1, attempts + 1):
        try:
            raw = _call_ollama(current_prompt, model, images=images, options=options, format_json=json_format,
                               task=label)
        except GenerationCancelled:
            raise  # ni repli texte, ni nouvelle tentative : plus personne n'attend
        except ModelOutOfMemory as exc:
            last_error = exc  # ni repli texte (le modèle est le même), ni nouvelle tentative
            break
        except Exception as exc:
            if images:
                logger.warning("Génération %s avec image échouée : %s — nouvel essai sans image.",
                               label, _image_retry_reason(exc))
                images = []
                try:
                    raw = _call_ollama(current_prompt, model, images=[], options=options, format_json=json_format,
                                       task=label)
                except ModelOutOfMemory as text_exc:
                    last_error = text_exc
                    break
                except Exception as text_exc:
                    last_error = text_exc
                    logger.debug(
                        "Appel LLM %s sans image échoué tentative %s/%s: %s",
                        label,
                        attempt,
                        attempts,
                        text_exc,
                    )
                    if attempt < attempts and time.monotonic() < deadline:
                        current_prompt = prompt
                        continue
                    break
            else:
                last_error = exc
                logger.debug(
                    "Appel LLM %s échoué tentative %s/%s: %s",
                    label,
                    attempt,
                    attempts,
                    exc,
                )
                if attempt < attempts and time.monotonic() < deadline:
                    current_prompt = prompt
                    continue
                break
        last_raw = raw
        parsed = parser(raw)
        if parsed is not None:
            return parsed
        logger.debug("JSON LLM %s non conforme tentative %s/%s", label, attempt, attempts)
        if time.monotonic() >= deadline:
            logger.debug("Budget de la tâche %s épuisé : plus de réparation", label)
            break
        if attempt < attempts:
            current_prompt = _build_json_repair_prompt(label, prompt, raw)

    logger.debug("Dernière réponse JSON invalide %s: %s", parser, last_raw[:500])
    if isinstance(last_error, ModelOutOfMemory) and label in _OOM_EXPLAINED_TASKS:
        raise last_error
    fallback = _fallback_json_result(label, prompt, parser, last_raw, fallback_context)
    if fallback is not None:
        reason = f"erreur appel: {last_error}" if last_error else "JSON invalide"
        logger.warning("LLM %s non exploitable après %s tentative(s), repli local (%s).", label, attempts, reason)
        return fallback
    if isinstance(last_error, ModelOutOfMemory):
        raise last_error  # message déjà destiné à l'étudiant : pas d'enveloppe technique
    if last_error is not None:
        raise RuntimeError(f"Échec LLM {label} après {attempts} tentative(s): {last_error}") from last_error
    raise ValueError(f"Réponse LLM JSON invalide après {attempts} tentative(s).")


def _build_json_repair_prompt(label: str, original_prompt: str, raw_response: str) -> str:
    raw = (raw_response or "").strip()[:2800]
    schema = {
        "question": """
{
  "question_type": "open",
  "question": "question courte",
  "choices": [],
  "expected_answer": "réponse attendue",
  "evaluation_criteria": ["critère"],
  "paragraph_mask": {"enabled": false}
}""",
        "evaluation": """
{
  "verdict": "partial",
  "feedback": "retour bref",
  "completion": "",
  "hint": "",
  "metacog_signals": {},
  "curiosity_signals": {},
  "creativity_signals": {},
  "answer_to_user_question": null,
  "flashcard": null
}""",
        "rephrasing": """
{
  "rephrasing_angle": "angle choisi",
  "rephrased_paragraph": "reformulation fidèle",
  "note": "note brève"
}""",
        "session_summary": """
{
  "session_summary": {
    "duration_s": 0,
    "paragraphs_read": 0,
    "flashcards_created": 0,
    "rephrasings_count": 0,
    "success_rate": 0.0,
    "qualitative_summary": "phrase courte",
    "metacognitive_questions": ["question 1", "question 2", "question 3"]
  }
}""",
        "meta_cognition_analysis": """
{
  "score_delta": 0.0,
  "score": 50.0,
  "reasoning": "raisonnement bref",
  "detected_signals": {}
}""",
        "chapter_summary": """
{
  "chapter_summary": {
    "title": "titre",
    "overview": "synthèse courte",
    "recap_qa": [
      {"question": "question 1", "answer": "réponse 1"},
      {"question": "question 2", "answer": "réponse 2"},
      {"question": "question 3", "answer": "réponse 3"}
    ]
  }
}""",
        "curiosity_hook": """
{
  "curiosity_hook": "phrase d'accroche",
  "tone": "concrete",
  "link_with_chapter": "lien bref",
  "estimated_accessibility": 0.6
}""",
        "quiz_analysis": """
{"analysis": "synthèse courte"}""",
        "document_digest": """
{"subject": "culture", "summary": "phrase courte décrivant le contenu du document", "keywords": ["mot-clé 1", "mot-clé 2", "mot-clé 3"]}""",
        "assistant_answer": """
{
  "answer": "réponse claire",
  "metacog_signals": {},
  "curiosity_signals": {}
}""",
        "assistant_intervention": """
{
  "should_intervene": false,
  "kind": "offer_help",
  "message": "",
  "question": ""
}""",
    }.get(label, "{...}")
    original = (original_prompt or "").strip()[:3200]
    return f"""La réponse suivante n'a pas respecté le contrat JSON attendu.
Réécris-la en un unique objet JSON valide, sans Markdown, sans commentaire et sans texte autour.
Garde le sens de la réponse précédente. Si elle est tronquée ou ambiguë, régénère depuis le prompt initial.
Si une information optionnelle manque, utilise une valeur neutre.
Pour une question, question_type doit être exactement une de ces valeurs :
{question_types.keys_line()}.

Tâche : {label}
Format attendu :
{schema}

Réponse précédente à réparer :
---
{raw}
---

Prompt initial utile en cas de réponse tronquée :
---
{original}
---"""


def _fallback_json_result(label: str, prompt: str, parser: Parser, last_raw: str = "",
                          context: dict | None = None) -> dict | None:
    """Réponse de secours quand le modèle n'a rien d'exploitable à donner.

    `context` est ce que l'appelant savait (cf. `fallback_context`). Les deux
    replis qui nommaient un titre le lisent là ; les quinze autres continuent
    de réanalyser le prompt, sans modification — réécrire les dix-sept serait
    un refactor sans rapport avec le bouchon qui fuyait."""
    if last_raw:
        parsed = parser(_closed_json_candidate(last_raw))
        if parsed is not None:
            return parsed

    if label == "question":
        return _fallback_question_from_prompt(prompt)
    if label == "evaluation":
        return _fallback_evaluation_from_prompt(prompt)
    if label == "assistant_answer":
        return _fallback_follow_up_from_prompt(prompt)
    if label == "assistant_intervention":
        # En dégradé, l'assistant se tait plutôt que d'inventer une intervention.
        return {"should_intervene": False, "kind": "offer_help", "message": "", "question": ""}
    if label == "rephrasing":
        return _fallback_rephrasing_from_prompt(prompt)
    if label == "session_summary":
        return _fallback_session_summary_from_prompt(prompt)
    if label == "meta_cognition_analysis":
        return _fallback_meta_cognition_analysis_from_prompt(prompt)
    if label == "chapter_summary":
        return _fallback_chapter_summary(context or {}, prompt)
    if label == "curiosity_hook":
        return _fallback_curiosity_hook(context or {}, prompt)
    # quiz_analysis : pas de repli local. Cours à renforcer et matières faibles
    # sont calculés par `services.quiz` ; sans LLM, le bilan s'affiche sans texte
    # d'analyse plutôt qu'avec une phrase générique qui ne dirait rien de vrai.
    if label == "document_digest":
        return _fallback_document_digest_from_prompt(prompt)
    return None


def _closed_json_candidate(text: str) -> str:
    stripped = (text or "").strip()
    if not stripped:
        return stripped
    stack: list[str] = []
    in_string = False
    escaped = False
    for char in stripped:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            stack.append("}")
        elif char == "[":
            stack.append("]")
        elif char in "}]":
            if stack and stack[-1] == char:
                stack.pop()
    suffix = ""
    if in_string:
        if escaped:
            suffix += "\\"
        suffix += '"'
    while stack:
        suffix += stack.pop()
    return stripped + suffix


# Types que le repli hors-ligne sait vraiment fabriquer sans LLM : ceux dont la
# consigne est générique. Sous-ensemble assumé du registre — « ordering » exige des
# étapes réelles, « recall » un masque, « error_detection » une erreur plausible :
# hors-ligne, on retombe alors sur la question dictée par le contenu de la page.
_FALLBACK_PREFERRED_TYPES = frozenset({
    "open", "comprehension", "curiosity", "metacognition", "anticipation",
    "teach_back", "elaboration_why", "connection", "counterexample",
})


def _fallback_question_from_prompt(prompt: str) -> dict | None:
    english = current_lang() == "en"
    paragraph = (
        _extract_prompt_section(prompt, "Paragraphe à vérifier")
        or _extract_prompt_section(prompt, "Paragraph to assess")
    )
    paragraph = re.sub(r"\s+", " ", paragraph).strip()
    source_block_id = _extract_source_block_id(prompt)
    topic = _fallback_topic_from_paragraph(paragraph)
    topic_ref = f'"{topic}"' if english and topic else f"« {topic} »" if topic else ""
    has_math = _looks_like_math(paragraph)
    has_table = "[Tableau" in paragraph or "[Table" in paragraph or "|" in paragraph
    has_figure = "[Figure" in paragraph
    existing_question = _extract_first_question(paragraph)
    preferred_type = _extract_preferred_question_type(prompt)
    if "Stratégie : diversifier les types de questions" in prompt or "Strategy : diversify question types" in prompt:
        preferred_type = ""
    needs_pause_hint = (
        "Attention actuelle sous le seuil 45" in prompt
        or "Current attention below threshold 45" in prompt
    )

    if existing_question:
        question_type = "comprehension"
        question = existing_question
        if english:
            expected = "Answer the question present in the passage directly, using the provided text."
            criteria = ["Answers the passage question", "Uses the information available in the paragraph"]
        else:
            expected = "Il faut répondre directement à la question présente dans le passage, en s'appuyant sur le texte fourni."
            criteria = [
                "Répond à la question du passage",
                "S'appuie sur les informations disponibles dans le paragraphe",
            ]
    elif has_figure:
        question_type = "visualization"
        if english:
            question = (
                f"What should you observe in the figure to understand the role of {topic_ref} in this passage?"
                if topic_ref else
                "What should you observe in the figure to understand the main idea of this passage?"
            )
            expected = "Describe the visual element or relationship indicated by the passage and connect it to the main idea."
            criteria = ["Identifies the relevant visual element", "Connects the representation to the passage idea"]
        else:
            if topic_ref:
                question = f"Que dois-tu observer dans la figure pour comprendre le rôle de {topic_ref} dans ce passage ?"
            else:
                question = "Que dois-tu observer dans la figure pour comprendre l'idée principale de ce passage ?"
            expected = "Il faut décrire l'élément visuel ou la relation indiquée par le passage et le relier à l'idée principale."
            criteria = [
                "Identifie l'élément visuel pertinent",
                "Relie la représentation à l'idée du passage",
            ]
    elif has_table:
        question_type = "application"
        if english:
            question = (
                f"Based on the table, what comparison or trend stands out about {topic_ref}?"
                if topic_ref else
                "Based on the table, what main comparison or trend stands out?"
            )
            expected = "Use the table data or trends and connect them to the passage."
            criteria = ["Identifies a table datum, comparison, or trend", "Connects this observation to the passage idea"]
        else:
            if topic_ref:
                question = f"D'après le tableau, quelle comparaison ou tendance ressort à propos de {topic_ref} ?"
            else:
                question = "D'après le tableau, quelle comparaison ou tendance principale ressort ?"
            expected = "Il faut utiliser les données ou tendances du tableau et les relier au passage."
            criteria = [
                "Repère une donnée, une comparaison ou une tendance du tableau",
                "Relie cette observation à l'idée du passage",
            ]
    elif has_math:
        question_type = "application"
        if english:
            question = (
                f"In the formula from the passage, what does {topic_ref} help obtain or compare?"
                if topic_ref else
                "In the formula from the passage, what does it help obtain or compare?"
            )
            expected = "Explain the role of the formula or mathematical notation in the passage's reasoning."
            criteria = ["Reuses the passage notation correctly", "Explains the formula's role in the reasoning"]
        else:
            if topic_ref:
                question = f"Dans la formule du passage, que permet d'obtenir ou de comparer {topic_ref} ?"
            else:
                question = "Dans la formule du passage, que permet-on d'obtenir ou de comparer ?"
            expected = "Il faut expliquer le rôle de la formule ou des notations mathématiques dans le raisonnement du passage."
            criteria = [
                "Réutilise correctement les notations du passage",
                "Explique le rôle de la formule dans le raisonnement",
            ]
    else:
        question_type = "open"
        if english:
            if topic_ref:
                question = f"What role does {topic_ref} play in the main idea of this passage?"
                expected = f"Explain the role of {topic_ref} in the passage in your own words."
            else:
                question = "What new clarification does this passage add to the main idea?"
                expected = "Reformulate the central contribution of the passage in your own words."
            criteria = ["Identifies the central idea", "Uses the passage content"]
        else:
            if topic_ref:
                question = f"Quel rôle joue {topic_ref} dans l'idée principale de ce passage ?"
                expected = f"Il faut expliquer le rôle de {topic_ref} dans le passage, avec ses propres mots."
            else:
                question = "Quelle précision nouvelle ce passage ajoute-t-il à l'idée principale ?"
                expected = "Il faut reformuler l'apport central du passage avec ses propres mots."
            criteria = [
                "Repère l'idée centrale",
                "S'appuie sur le contenu du passage",
            ]
    if preferred_type in _FALLBACK_PREFERRED_TYPES and not existing_question:
        question_type, question, expected, criteria = _fallback_preferred_question(
            preferred_type,
            topic_ref,
            paragraph,
        )
    return parse_question({
        "question_type": question_type,
        "question": question,
        "choices": [],
        "expected_answer": expected,
        "evaluation_criteria": criteria,
        "session_hint": t("qa.low_attention_hint") if needs_pause_hint else "",
        "source_block_id": source_block_id,
        "paragraph_mask": {"enabled": False},
    })


def _extract_source_block_id(prompt: str) -> str:
    match = re.search(r'"source_block_id"\s*:\s*"([^"]*)"', prompt or "")
    return match.group(1).strip() if match else ""


def _extract_preferred_question_type(prompt: str) -> str:
    match = re.search(r'(?:Type pédagogique cible|Target pedagogical type)\s*:\s*"([^"]+)"', prompt or "")
    if not match:
        return ""
    value = match.group(1).strip().lower()
    return value if value in question_types.KEYS else ""


def _fallback_preferred_question(
    preferred_type: str,
    topic_ref: str,
    paragraph: str,
) -> tuple[str, str, str, list[str]]:
    english = current_lang() == "en"
    focus = topic_ref or ("the main idea of the passage" if english else "l'idée principale du passage")
    if preferred_type == "curiosity":
        if english:
            return (
                "curiosity",
                f"What new question would you like to explore about {focus}, while staying connected to the passage?",
                "Formulate a lead or hypothesis grounded in the passage.",
                ["Formulates a relevant curiosity", "Stays connected to the passage content"],
            )
        return (
            "curiosity",
            f"Quelle question nouvelle te donne envie d'explorer {focus}, tout en restant liée au passage ?",
            "Il faut formuler une piste ou une hypothèse ancrée dans le passage.",
            ["Formule une curiosité pertinente", "Reste relié au contenu du passage"],
        )
    if preferred_type == "metacognition":
        if english:
            return (
                "metacognition",
                f"How would you check that you really understand {focus}?",
                "Describe a checking strategy or personal reformulation.",
                ["Describes a comprehension strategy", "Identifies what needs to be checked"],
            )
        return (
            "metacognition",
            f"Comment t'y prendrais-tu pour vérifier que tu comprends bien {focus} ?",
            "Il faut décrire une stratégie de vérification ou de reformulation personnelle.",
            ["Décrit une stratégie de compréhension", "Identifie ce qui doit être vérifié"],
        )
    if preferred_type == "anticipation":
        if english:
            return (
                "anticipation",
                f"What point might be difficult in {focus}, and how would you detect it?",
                "Anticipate a plausible difficulty and propose a concrete cue.",
                ["Identifies a possible difficulty", "Proposes a sign or method to check it"],
            )
        return (
            "anticipation",
            f"Quel point pourrait te poser difficulté dans {focus}, et comment le repérerais-tu ?",
            "Il faut anticiper une difficulté plausible et proposer un repère concret.",
            ["Repère une difficulté possible", "Propose un signe ou une méthode pour la vérifier"],
        )
    if preferred_type == "comprehension":
        if english:
            return (
                "comprehension",
                f"What explicit information does the passage give about {focus}?",
                "Extract the information directly provided by the passage.",
                ["Uses explicit information", "Answers briefly and faithfully"],
            )
        return (
            "comprehension",
            f"Quelle information explicite le passage donne-t-il sur {focus} ?",
            "Il faut extraire l'information directement fournie par le passage.",
            ["S'appuie sur une information explicite", "Répond de façon courte et fidèle"],
        )
    if preferred_type == "teach_back":
        if english:
            return (
                "teach_back",
                f"Explain {focus} in two sentences to someone who has never seen it, without technical jargon.",
                "Reformulate the notion simply, without jargon, while staying faithful to the passage.",
                ["Explanation understandable by a beginner", "No jargon", "Stays faithful to the passage"],
            )
        return (
            "teach_back",
            f"Explique {focus} en deux phrases à quelqu'un qui ne l'a jamais vu, sans jargon technique.",
            "Il faut reformuler la notion simplement, sans jargon, en restant fidèle au passage.",
            ["Explication compréhensible par un débutant", "Sans jargon", "Reste fidèle au passage"],
        )
    if preferred_type == "elaboration_why":
        if english:
            return (
                "elaboration_why",
                f"Why is what the passage states about {focus} true, rather than the opposite?",
                "Justify with the mechanism or reason given in the passage.",
                ["Gives a justification, not a restatement", "Relies on the passage"],
            )
        return (
            "elaboration_why",
            f"Pourquoi ce que le passage affirme sur {focus} est-il vrai, plutôt que l'inverse ?",
            "Il faut justifier par le mécanisme ou la raison donnée dans le passage.",
            ["Donne une justification, pas une reformulation", "S'appuie sur le passage"],
        )
    if preferred_type == "connection":
        if english:
            return (
                "connection",
                f"What does {focus} connect to in what you have already read or answered?",
                "Name a link with an earlier notion and say what the two have in common.",
                ["Names an explicit link", "Justifies what the two elements share"],
            )
        return (
            "connection",
            f"À quoi {focus} se relie-t-il dans ce que tu as déjà lu ou répondu ?",
            "Il faut nommer un lien avec une notion antérieure et dire ce que les deux ont en commun.",
            ["Nomme un lien explicite", "Justifie ce que les deux éléments partagent"],
        )
    if preferred_type == "counterexample":
        if english:
            return (
                "counterexample",
                f"Under what condition would what the passage states about {focus} stop being true?",
                "Give a counterexample or name the condition that breaks the statement.",
                ["Identifies a validity condition", "Stays grounded in the passage"],
            )
        return (
            "counterexample",
            f"Dans quel cas ce que le passage affirme sur {focus} cesserait-il d'être vrai ?",
            "Il faut donner un contre-exemple ou nommer la condition qui casse l'affirmation.",
            ["Identifie une condition de validité", "Reste ancré dans le passage"],
        )
    topic = topic_ref or _fallback_topic_from_paragraph(paragraph) or ("this passage" if english else "ce passage")
    if english:
        return (
            "open",
            f"Reformulate in your own words what the passage says about {topic}.",
            "Reformulate the central idea without copying the text.",
            ["Reformulates the central idea", "Stays faithful to the passage"],
        )
    return (
        "open",
        f"Reformule avec tes propres mots ce que le passage affirme sur {topic}.",
        "Il faut reformuler l'idée centrale sans copier le texte.",
        ["Reformule l'idée centrale", "Reste fidèle au passage"],
    )


def _looks_like_math(paragraph: str) -> bool:
    text = paragraph or ""
    if "$" in text or "\\" in text:
        if re.search(r"\\(?:sim|ln|sin|cos|tan|frac|sqrt|sum|int|lim|to|rightarrow)\b", text):
            return True
        if "$" in text:
            return True
    if re.search(r"[=<>≤≥≠≈∞∑∫√]", text):
        return True
    if re.search(r"\b[A-Za-z]\s*[_^]\s*\{?[A-Za-z0-9]", text):
        return True
    if re.search(r"\d+(?:[.,]\d+)?\s*[+*/−-]\s*\d+(?:[.,]\d+)?", text):
        return True
    return False


def _extract_first_question(paragraph: str) -> str:
    match = re.search(r"([^.!?]{8,220}\?)", paragraph or "")
    return re.sub(r"\s+", " ", match.group(1)).strip() if match else ""


def _fallback_topic_from_paragraph(paragraph: str) -> str:
    text = _clean_paragraph_for_topic(paragraph)
    candidates: list[str] = []
    patterns = (
        r"\b\d+D\s+U-?Net\b",
        r"\bU-?Net\b",
        r"\b[A-Z]{2,}(?:[- ][A-Z0-9]{2,})*\b",
        r"\b[A-Z][A-Za-z0-9]+(?:[- ][A-Z][A-Za-z0-9]+)+\b",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, text):
            candidate = re.sub(r"\s+", " ", match.group(0)).strip()
            if _usable_topic(candidate) and candidate not in candidates:
                candidates.append(candidate)
    if candidates:
        return candidates[0]

    words = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9][A-Za-zÀ-ÖØ-öø-ÿ0-9'’-]{3,}", text)
    meaningful: list[str] = []
    for word in words:
        token = _topic_token(word)
        if token and token not in _FALLBACK_TOPIC_STOPWORDS:
            meaningful.append(word.strip("’'-.;,"))
        if len(meaningful) >= 3:
            break
    return " ".join(meaningful)


def _clean_paragraph_for_topic(paragraph: str) -> str:
    text = paragraph or ""
    text = re.sub(r"\[(?:Tableau|Table|Figure|Formule|Formula)[^\]:]*:\s*([^\]]+)\]", r" \1 ", text, flags=re.IGNORECASE)
    text = re.sub(r"\[[^\]]+\]", " ", text)
    text = re.sub(r"\$.*?\$", " ", text)
    text = re.sub(r"\|", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _usable_topic(candidate: str) -> bool:
    token = _topic_token(candidate)
    if len(token) < 3:
        return False
    if token in _FALLBACK_TOPIC_STOPWORDS:
        return False
    return not token.isdigit()


def _topic_token(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (value or "").lower()).strip("_")


_FALLBACK_TOPIC_STOPWORDS = {
    "about",
    "after",
    "also",
    "avec",
    "been",
    "cette",
    "dans",
    "des",
    "does",
    "dont",
    "elle",
    "entre",
    "figure",
    "from",
    "have",
    "into",
    "leur",
    "more",
    "pour",
    "présente",
    "present",
    "results",
    "sans",
    "sont",
    "sur",
    "table",
    "tableau",
    "that",
    "the",
    "this",
    "une",
    "using",
    "with",
}


def _fallback_evaluation_from_prompt(prompt: str) -> dict | None:
    user_answer = _extract_prompt_section(prompt, "Réponse de l'étudiant")
    normalized_answer = re.sub(r"\s+", " ", user_answer).strip()
    if not normalized_answer:
        verdict = "incorrect"
        feedback = "Je n'ai pas reçu de réponse exploitable pour valider ce point."
        hint = "Repars de la phrase principale du paragraphe et reformule-la avec tes mots."
        completion = ""
    elif len(normalized_answer) < 24:
        verdict = "partial"
        feedback = "Ta réponse donne une piste, mais elle reste trop courte pour être validée finement."
        completion = "Ajoute l'idée principale du paragraphe et les notations utiles."
        hint = ""
    else:
        verdict = "partial"
        feedback = (
            "Je n'ai pas pu analyser automatiquement la réponse, mais elle contient assez "
            "d'éléments pour continuer avec prudence."
        )
        completion = "Vérifie que ta réponse reprend bien l'idée attendue du paragraphe."
        hint = ""

    return parse_evaluation({
        "verdict": verdict,
        "feedback": feedback,
        "completion": completion,
        "hint": hint,
        "metacog_signals": {
            "context_comprehension": 0.0,
            "creativity": 0.0,
            "attention": 0.0,
            "retention": 0.0,
            "curiosity": 0.0,
            "meta_cognition": 0.0,
        },
        "curiosity_signals": {},
        "creativity_signals": {},
        "answer_to_user_question": None,
        "flashcard": None,
    })


def _fallback_follow_up_from_prompt(prompt: str) -> dict | None:
    paragraph = re.sub(r"\s+", " ", _extract_prompt_section(prompt, "Paragraphe source")).strip()
    user_question = re.sub(r"\s+", " ", _extract_prompt_section(prompt, "Question de l'étudiant")).strip()
    topic = _fallback_topic_from_paragraph(paragraph)
    if paragraph:
        focus = f" sur {topic}" if topic else ""
        answer = (
            f"Le passage permet surtout de revenir au point central{focus}. "
            "Pour avancer, relis la phrase qui porte la définition, la relation ou l'exemple, "
            "puis reformule-la avec tes propres mots."
        )
    else:
        answer = (
            "Je n'ai pas assez de contexte exploitable pour répondre finement. "
            "Repars de la notion mentionnée dans ta question et formule ce que tu sais déjà, "
            "puis isole le point précis qui bloque."
        )
    if user_question:
        answer += f" Ta question était : « {user_question[:180]} »."
    return parse_follow_up({
        "answer": answer,
        "metacog_signals": {"curiosity": 1.0},
        "curiosity_signals": {"asked_follow_up_question": True},
    })


def _fallback_rephrasing_from_prompt(prompt: str) -> dict | None:
    paragraph = _extract_prompt_section(prompt, "Paragraphe original")
    paragraph = re.sub(r"\s+", " ", paragraph).strip()
    if not paragraph:
        return None
    return parse_rephrasing({
        "rephrasing_angle": "reformulation locale",
        "rephrased_paragraph": paragraph,
        "note": "Reprends le passage lentement et repère le mot ou la notation qui porte l'idée principale.",
    })


# Le bilan de séance du repli local : un texte générique, qui ne dit rien de la
# séance. Affiché au sas faute de mieux, il n'est jamais persisté comme un bilan
# (services/session.session_analysis).
SESSION_SUMMARY_FALLBACK = "Session résumée localement : les indicateurs principaux ont été conservés."


def _fallback_session_summary_from_prompt(prompt: str) -> dict | None:
    data = _extract_prompt_json(prompt, "Données de session") or {}
    if not isinstance(data, dict):
        data = {}
    duration = _safe_int(data.get("duration_s", data.get("duration", 0)))
    paragraphs = _safe_int(data.get("paragraphs_read", data.get("paragraphs", 0)))
    flashcards = _safe_int(data.get("flashcards_created", data.get("flashcards", 0)))
    rephrasings = _safe_int(data.get("rephrasings_count", data.get("rephrasings", 0)))
    success_rate = _safe_float(data.get("success_rate", data.get("successRate", 0.0)))
    if success_rate > 1.0:
        success_rate = success_rate / 100.0
    return parse_session_summary({
        "session_summary": {
            "duration_s": max(0, duration),
            "paragraphs_read": max(0, paragraphs),
            "flashcards_created": max(0, flashcards),
            "rephrasings_count": max(0, rephrasings),
            "success_rate": max(0.0, min(1.0, success_rate)),
            "qualitative_summary": SESSION_SUMMARY_FALLBACK,
            "metacognitive_questions": _fallback_meta_questions(seed=data.get("session_id")),
        }
    })


def _fallback_meta_cognition_analysis_from_prompt(prompt: str) -> dict | None:
    from metacog.reflection import fallback_meta_cognition_analysis

    questions = _extract_prompt_json(prompt, "Questions")
    answers = _extract_prompt_json(prompt, "Réponses de l'utilisateur")
    context = _extract_prompt_json(prompt, "Contexte de session")
    profile = _extract_prompt_json(prompt, "Profil utilisateur")
    analysis = fallback_meta_cognition_analysis(
        questions if isinstance(questions, list) else [],
        answers if isinstance(answers, list) else [],
        context if isinstance(context, dict) else {},
        profile if isinstance(profile, dict) else {},
    )
    return parse_meta_cognition_analysis(analysis)


def _fallback_chapter_summary(context: dict, prompt: str = "") -> dict | None:
    """Synthèse de chapitre sans LLM, dans la langue de l'interface."""
    title = (context.get("chapter_title") or "").strip() or _extract_line_after_prefix(prompt, "Chapitre :")
    items = context.get("paragraphs_summary") or _extract_prompt_json(prompt, "Éléments lus dans le chapitre")
    overview = _fallback_overview_from_items(items)
    return parse_chapter_summary({
        "chapter_summary": {
            "title": title or t("llm.fallback.chapter"),
            "overview": overview,
            "recap_qa": [
                {"question": t("llm.fallback.recap_q1"), "answer": overview},
                {"question": t("llm.fallback.recap_q2"), "answer": t("llm.fallback.recap_a2")},
                {"question": t("llm.fallback.recap_q3"), "answer": t("llm.fallback.recap_a3")},
            ],
        }
    })


def _fallback_curiosity_hook(context: dict, prompt: str = "") -> dict | None:
    """Accroche sans LLM, dans la langue de l'interface.

    Le titre vient du CONTEXTE de l'appelant. La ré-analyse du prompt reste en
    dernier recours (un appelant qui ne passe rien continue de marcher) — mais
    elle ne peut plus ramener de mot-bouchon : les prompts n'en écrivent plus
    (cf. `prompts._context_line`). C'est la panne de la capture : « Entre dans
    non renseigné en cherchant le lien… »."""
    chapter = (context.get("chapter_title") or "").strip() or _extract_line_after_prefix(prompt, "- Chapitre :")
    subchapter = (context.get("subchapter_title") or "").strip() or _extract_line_after_prefix(prompt, "- Sous-chapitre :")
    target = subchapter or chapter
    return parse_curiosity_hook({
        "curiosity_hook": t("llm.fallback.hook", target=target) if target else t("llm.fallback.hook_untitled"),
        "tone": "concrete",
        "link_with_chapter": chapter or target,
        "estimated_accessibility": 0.7,
    })


def _fallback_document_digest_from_prompt(prompt: str) -> dict | None:
    """Fiche de document sans LLM (Ollama éteint ou sortie inexploitable).

    Ni le rangement ni la recherche ne doivent dépendre d'Ollama : on retombe sur
    la matière heuristique, la première phrase utile de l'extrait comme résumé,
    et des mots-clés tirés du titre puis de l'extrait.
    """
    from utils.tags import fallback_document_keywords

    doc_title = (
        _extract_line_after_prefix(prompt, "Titre du document :")
        or _extract_line_after_prefix(prompt, "Document title:")
    )
    excerpt = (
        _extract_prompt_section(prompt, "Début du document")
        or _extract_prompt_section(prompt, "Beginning of the document")
    )
    return parse_document_digest({
        "subject": _heuristic_subject(f"{doc_title}\n{excerpt}"),
        "summary": _heuristic_document_summary(excerpt),
        "keywords": fallback_document_keywords(doc_title, excerpt),
    })


def _heuristic_document_summary(excerpt: str) -> str:
    """Première phrase substantielle de l'extrait — descriptif, jamais inventé.

    Une page de garde donne souvent une ligne parfaitement parlante. Si rien ne
    dépasse 40 caractères, on renvoie "" : le ruban se replie côté interface
    plutôt que d'afficher une bouillie.
    """
    text = " ".join((excerpt or "").split())
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        candidate = sentence.strip(" -–—•")
        if len(candidate) >= 40:
            return candidate
    return text if len(text) >= 40 else ""


def _fallback_meta_questions(previous_questions: list[str] | None = None, seed=None) -> list[str]:
    from metacog.reflection import normalize_meta_cognition_questions

    return normalize_meta_cognition_questions([], previous_questions=previous_questions or [], seed_context=seed)


def _extract_prompt_section(prompt: str, title: str) -> str:
    marker, start = _find_prompt_marker(prompt, title)
    if start == -1:
        return ""
    body = prompt[start + len(marker):]
    fence_start = body.find("---")
    if fence_start == -1:
        return body[:800]
    body = body[fence_start + 3:]
    fence_end = body.find("---")
    return body[:fence_end if fence_end != -1 else 800]


def _extract_prompt_json(prompt: str, title: str):
    marker, start = _find_prompt_marker(prompt, title)
    if start == -1:
        return None
    return _extract_first_json_value(prompt[start + len(marker):])


def _find_prompt_marker(prompt: str, title: str) -> tuple[str, int]:
    for marker in (f"{title} :", f"{title}:"):
        start = (prompt or "").find(marker)
        if start != -1:
            return marker, start
    return "", -1


def _extract_first_json_value(text: str):
    for start, char in enumerate(text or ""):
        if char not in "{[":
            continue
        stack: list[str] = []
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            current = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif current == "\\":
                    escaped = True
                elif current == '"':
                    in_string = False
                continue
            if current == '"':
                in_string = True
            elif current == "{":
                stack.append("}")
            elif current == "[":
                stack.append("]")
            elif current in "}]":
                if not stack or stack[-1] != current:
                    break
                stack.pop()
                if not stack:
                    candidate = text[start:index + 1]
                    try:
                        return json.loads(candidate)
                    except json.JSONDecodeError:
                        return None
    return None


def _extract_line_after_prefix(prompt: str, prefix: str) -> str:
    for line in (prompt or "").splitlines():
        stripped = line.strip()
        if stripped.startswith(prefix):
            return stripped[len(prefix):].strip()
    return ""


def _fallback_overview_from_items(items) -> str:
    snippets: list[str] = []
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict):
                text = item.get("summary") or item.get("text") or item.get("paragraph") or item.get("content")
            else:
                text = item
            clean = re.sub(r"\s+", " ", str(text or "")).strip()
            if clean:
                snippets.append(clean)
            if len(" ".join(snippets)) >= 220:
                break
    elif isinstance(items, dict):
        for key in ("summary", "overview", "text", "content"):
            if items.get(key):
                snippets.append(re.sub(r"\s+", " ", str(items[key])).strip())
                break
    overview = " ".join(snippets).strip()
    if overview:
        return overview[:420]
    return "Le chapitre contient plusieurs notions à reprendre progressivement."


def _safe_int(value) -> int:
    try:
        return int(float(str(value).replace(",", ".")))
    except (TypeError, ValueError):
        return 0


def _safe_float(value) -> float:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return 0.0


def _heuristic_subject(text: str) -> str:
    lower = (text or "").lower()
    # Ordre : du plus spécifique au plus générique (la 1re correspondance gagne).
    if re.search(r"\b(math|suite|fonction|équation|equation|théorème|theoreme|dérivée|derivee|intégrale|integrale|matrice|algèbre|algebre|géométrie|geometrie)\b", lower):
        return "mathématiques"
    if re.search(r"\b(physique|mécanique|mecanique|électron|electron|quantique|relativité|relativite|newton|onde|force|champ magnétique|magnetique)\b", lower):
        return "physique"
    if re.search(r"\b(chimie|molécule|molecule|atome|réaction|reaction|acide|base|ion|liaison|chimique|oxyd)\b", lower):
        return "chimie"
    if re.search(r"\b(biologie|cellule|adn|gène|gene|cellulaire|enzyme|organisme|évolution|evolution|écosystème|ecosysteme|protéine|proteine)\b", lower):
        return "biologie"
    if re.search(r"\b(programmation|algorithme|algorithm|python|software|logiciel|donnée|donnee|réseau|reseau|network|informatique|informatics|computing|machine learning|base de données|code source)\b", lower):
        return "informatique"
    if re.search(r"\b(ingénierie|ingenierie|engineering|technologie|technique|circuit|moteur|conception|fabrication|matériau|materiau)\b", lower):
        return "technologie"
    if re.search(r"\b(médecine|medecine|anatomie|pathologie|symptôme|symptome|diagnostic|clinique|maladie|santé|sante|physiologie)\b", lower):
        return "médecine"
    if re.search(r"\b(droit|juridique|loi|législation|legislation|tribunal|contrat|jurisprudence|constitution|code civil|pénal|penal)\b", lower):
        return "droit"
    if re.search(r"\b(économie|economie|economics|marché|marche|inflation|pib|gdp|monnaie|offre|demande|macroéconomie|macroeconomie)\b", lower):
        return "économie"
    if re.search(r"\b(gestion|management|comptabilité|comptabilite|entreprise|marketing|finance|stratégie|strategie|ressources humaines)\b", lower):
        return "gestion"
    if re.search(r"\b(psychologie|psychology|cognition|comportement|émotion|emotion|inconscient|freud|mémoire|memoire|perception)\b", lower):
        return "psychologie"
    if re.search(r"\b(sociologie|sociology|société|societe|social|institution|classe sociale|durkheim|interaction)\b", lower):
        return "sociologie"
    if re.search(r"\b(philosophie|philosophy|métaphysique|metaphysique|éthique|ethique|épistémologie|epistemologie|kant|platon|conscience|morale)\b", lower):
        return "philosophie"
    if re.search(r"\b(guerre|siècle|siecle|empire|révolution|revolution|histoire|history|war|century|antiquité|antiquite|moyen âge|moyen age)\b", lower):
        return "histoire"
    if re.search(r"\b(carte|relief|climat|climate|territoire|continent|géographie|geographie|geography|population|urbanisation)\b", lower):
        return "géographie"
    if re.search(r"\b(littérature|litterature|roman|poésie|poesie|récit|recit|narration|auteur|œuvre|oeuvre|fiction)\b", lower):
        return "littérature"
    # Une matière par langue : nommer une langue étrangère l'emporte sur les
    # repères génériques de « français » (« grammaire anglaise » est de l'anglais).
    language = detect_language(lower)
    if language:
        return language
    if re.search(r"\b(grammaire|conjugaison|orthographe|texte|français|francais|vocabulaire|syntaxe|dictée|dictee)\b", lower):
        return "français"
    if re.search(r"\b(art|peinture|sculpture|dessin|architecture|esthétique|esthetique|artiste|tableau)\b", lower):
        return "arts"
    if re.search(r"\b(musique|music|harmonie|mélodie|melodie|rythme|partition|instrument|note de musique|gamme)\b", lower):
        return "musique"
    if re.search(r"\b(sport|eps|entraînement|entrainement|athlète|athlete|musculaire|exercice physique|compétition|competition)\b", lower):
        return "sport"
    if re.search(r"\b(religion|théologie|theologie|spiritualité|spiritualite|bible|coran|dieu|sacré|sacre|croyance)\b", lower):
        return "religion"
    if re.search(r"\b(sciences?|expérience|experience|énergie|energie|laboratoire|hypothèse|hypothese)\b", lower):
        return "sciences"
    return "culture"


def _call_ollama(prompt: str, model: str, images: list[str] | None = None, options: dict | None = None,
                 format_json: bool | dict = True, task: str = "") -> str:
    """Point d'étranglement de TOUTES les générations synchrones : délègue au
    fournisseur actif (services/llm_provider — Ollama local). `task` = label de
    la tâche (observabilité locale, jamais de contenu)."""
    from services.llm_provider import generate

    return generate(prompt, model=model, images=images, options=options, format_json=format_json, task=task)


def _call_ollama_http(prompt: str, model: str, images: list[str] | None = None, options: dict | None = None,
                      format_json: bool | dict = True, task: str = "") -> str:
    """Implémentation HTTP brute vers Ollama local (appelée par llm_provider).

    `model` vide = le modèle ACTIF (`services/llm_models.active`), résolu ici et
    non à l'import : c'est le seul endroit où toutes les générations passent, et
    les 31 valeurs par défaut d'argument qui portaient le nom en dur étaient
    évaluées une fois pour toutes au chargement du module. Un appelant qui
    impose un modèle n'est jamais écrasé.

    Le timeout socket est dérivé du budget de `task` (`settings.task_timeout_s`) :
    une tâche qui demande 3000 tokens ne peut pas tenir dans le budget d'une qui
    en demande 160."""
    model = model or _active_model()
    # La langue de l'interface voyage en position système (cf. build_system_prompt) :
    # c'est ce qui empêche un document anglais d'entraîner la réponse en anglais.
    payload_data = {
        "model": model,
        "system": build_system_prompt(_task_system_lang()),
        "prompt": prompt,
        "stream": False,
        "think": False,
        # Options du modèle ACTIF : `task_options` plafonne le num_ctx de la
        # tâche par ce que ce modèle tient (source unique, cf. settings).
        "options": options if options is not None else task_options(task),
        "keep_alive": keep_alive(),
    }
    if format_json:
        # Un schéma JSON (sorties structurées d'Ollama, ≥ 0.5 — tout Ollama qui
        # fait tourner gemma4) contraint le décodage lui-même ; sinon, mode JSON.
        payload_data["format"] = format_json if isinstance(format_json, dict) else "json"

    if images:
        payload_data["images"] = images

    payload = json.dumps(payload_data).encode()

    # `http.client` plutôt que `urlopen` : il faut GARDER la connexion sous la
    # main pour que `cancel_pending_generations()` puisse la couper depuis un
    # autre thread (cf. `_abort_inflight_generation`).
    url = urllib.parse.urlsplit(OLLAMA_URL)
    timeout_s = task_timeout_s(task)
    # Jamais au-delà de l'échéance de la tâche (`_TASK_DEADLINE`). Une tentative
    # coupée par CETTE borne ne dit rien de la vitesse de la machine : elle
    # n'étire pas les budgets.
    deadline = getattr(_TASK_DEADLINE, "value", None)
    capped = deadline is not None and deadline - time.monotonic() < timeout_s
    if capped:
        timeout_s = max(1.0, deadline - time.monotonic())
    conn = _OwnedHTTPConnection(url.hostname or "127.0.0.1", url.port or 80, timeout=timeout_s)
    with _INFLIGHT_LOCK:
        _inflight["conn"] = conn
        _inflight["cancelled"] = False
        _inflight["domain"] = getattr(_TASK_DOMAIN, "value", None) or _task_domain(task)
    started = time.monotonic()
    try:
        conn.connect()
        # Annulation arrivée avant l'envoi : on ne lance pas chez Ollama un
        # travail dont le résultat serait jeté.
        if _inflight_was_cancelled(conn):
            raise GenerationCancelled(f"Génération {task or '?'} annulée avant envoi")
        conn.request(
            "POST", url.path or "/api/generate", body=payload,
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        body = resp.read()
        if resp.status >= 400:
            detail = body.decode(errors="replace")[:500]
            _raise_if_out_of_memory(detail, model)
            raise RuntimeError(f"Ollama HTTP {resp.status}: {detail}")
        data = json.loads(body)
        if "error" in data:
            _raise_if_out_of_memory(str(data["error"]), model)
            raise RuntimeError(f"Ollama error: {data['error']}")
        response = data.get("response", "")
        _record_call_metrics(task, data, time.monotonic() - started)
        throughput.record_call(data, model)
        _warn_if_context_overflow(task, data, payload_data["options"], bool(images))
    except GenerationCancelled:
        raise
    except (OSError, http.client.HTTPException) as exc:
        # Socket coupée par l'annulation : ce n'est pas une panne d'Ollama.
        if _inflight_was_cancelled(conn):
            raise GenerationCancelled(f"Génération {task or '?'} interrompue") from exc
        if isinstance(exc, TimeoutError) and not capped:
            # Le modèle travaillait, mais plus lentement que le budget ne le
            # supposait : les tentatives suivantes obtiendront plus de temps.
            throughput.record_timeout(model)
            logger.warning(
                "Génération %s expirée après %.0f s — machine plus lente que prévu, budgets étirés (%s)",
                task or "?", time.monotonic() - started, throughput.snapshot(model),
            )
        raise RuntimeError(f"Ollama indisponible: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Réponse Ollama invalide: {exc}") from exc
    finally:
        with _INFLIGHT_LOCK:
            if _inflight["conn"] is conn:
                _inflight["conn"] = None
                _inflight["cancelled"] = False
        conn.close()

    if not isinstance(response, str) or not response.strip():
        raise ValueError("Réponse Ollama vide")

    return response


def _warn_if_context_overflow(task: str, data: dict, options: dict, with_images: bool) -> None:
    """Rend visible une dégradation qu'Ollama ne signale pas au client.

    Un prompt texte seul plus long que `num_ctx` n'est PAS refusé : Ollama en
    tronque silencieusement le DÉBUT (rôle, contexte, profil) et répond quand
    même — seul le log serveur d'Ollama le mentionne. Avec image jointe, il
    refuse (exceed_context_size_error) et le client se replie sur le texte,
    d'où le repli. On ne peut pas désactiver la troncature via l'API ; on la
    détecte après coup : `prompt_eval_count` est le nombre de tokens réellement
    consommés par le prompt. S'il ne laisse pas la place de `num_predict`, soit
    le prompt a été tronqué, soit la réponse le sera. Le remède est dans
    config.settings.OLLAMA_TASK_OPTIONS (num_ctx de la tâche), pas ici."""
    if task == "calibration":
        return  # coupée à dessein : on mesure un débit, la réponse est jetée
    try:
        prompt_tokens = int(data.get("prompt_eval_count") or 0)
        num_ctx = int(options.get("num_ctx") or 0)
        num_predict = int(options.get("num_predict") or 0)
    except (TypeError, ValueError):
        return
    # Réponse arrêtée par num_predict : le JSON est coupé, et le parseur sait
    # le refermer silencieusement (`_complete_truncated_json`) — sans cette
    # ligne, une réponse tronquée à l'écran n'a aucune trace.
    if data.get("done_reason") == "length":
        logger.warning(
            "Réponse %s coupée par num_predict=%d (eval_count=%s) — relever num_predict dans OLLAMA_TASK_OPTIONS",
            task or "?", num_predict, data.get("eval_count"),
        )
    if not prompt_tokens or not num_ctx:
        return
    if prompt_tokens + num_predict > num_ctx:
        logger.warning(
            "Budget de contexte dépassé pour %s : prompt=%d tokens%s + num_predict=%d > num_ctx=%d "
            "(prompt tronqué par Ollama ou réponse coupée) — relever num_ctx dans OLLAMA_TASK_OPTIONS",
            task or "?",
            prompt_tokens,
            " (image comprise)" if with_images else "",
            num_predict,
            num_ctx,
        )


# ── Module langue — fonctions async ──────────────────────────────────────────

def generate_lang_correction_async(
    language: str,
    target_phrase: str,
    user_attempt: str,
    on_success,
    on_error,
    model: str = "",
) -> None:
    from llm.prompts import build_lang_correction_prompt
    from llm.schema_json import parse_lang_correction
    prompt = build_lang_correction_prompt(language, target_phrase, user_attempt)
    return _run_json_async(
        "lang_correction", prompt, parse_lang_correction, on_success, on_error, model
    )


# ── Séquenceur adaptatif : choix de type (léger) + contenu (paramétré par type) ──

_RENDER_KIND_TASK_LABEL: dict[str, str] = {
    "dialogue": "lang_content_dialogue",
    "reading": "lang_content_reading",
    "vocabulary": "lang_content_vocab",
    "phonetics": "lang_content_phonetics",
    "translation": "lang_content_translation",
    "dictation": "lang_content_dictation",
    "production": "lang_content_production",
    "writing": "lang_content_writing",
    "cloze": "lang_content_cloze",
    "ordering": "lang_content_ordering",
    "matching": "lang_content_matching",
    "transform": "lang_content_transform",
}


def plan_lesson_async(
    state: dict,
    level: str,
    language: str,
    phase: str,
    on_success,
    on_error,
    model: str = "",
) -> None:
    """Appel court : propose le THÈME d'une séance (l'arc des 10 slots est construit côté code)."""
    from llm.prompts import build_lang_lesson_plan_prompt
    from llm.schema_json import parse_lesson_plan
    prompt = build_lang_lesson_plan_prompt(state, level, language, phase)
    return _run_json_async(
        "lang_lesson_plan", prompt, parse_lesson_plan, on_success, on_error, model
    )


def generate_placement_test_async(
    language: str,
    script: str,
    on_success,
    on_error,
    model: str = "",
) -> None:
    """Génère un test de niveau complet (~15-20 items de difficulté croissante)."""
    from llm.prompts import build_lang_placement_prompt
    from llm.schema_json import parse_placement_test
    prompt = build_lang_placement_prompt(language, script)
    return _run_json_async(
        "lang_placement", prompt, parse_placement_test, on_success, on_error, model
    )


def evaluate_placement_async(
    language: str,
    summary: str,
    on_success,
    on_error,
    model: str = "",
) -> None:
    """Estime le niveau CEFR d'entrée à partir d'un résumé des réponses au test."""
    from llm.prompts import build_lang_placement_eval_prompt
    from llm.schema_json import parse_placement_eval
    prompt = build_lang_placement_eval_prompt(language, summary)
    return _run_json_async(
        "lang_placement_eval", prompt, parse_placement_eval, on_success, on_error, model
    )


def generate_session_content_async(
    language: str,
    session_type: str,
    profile: dict,
    weak_points,
    on_success,
    on_error,
    model: str = "",
    due_cards=None,
) -> None:
    """Génère le contenu d'UNE session, scope réduit, dispatché par render_kind.

    Réinjecte session_type/render_kind/label/kind dans le contenu renvoyé pour
    que le frontend sache quel composant de rendu utiliser. `due_cards` (cartes SR
    dues) alimente le quiz de révision en plus des erreurs (pont SR → séance).
    """
    from db.lang_db import SESSION_TYPE_RENDER_KIND, SESSION_TYPE_LABEL
    from llm.prompts import LANG_SESSION_PROMPT_BUILDERS
    from llm.schema_json import LANG_CONTENT_PARSERS

    render_kind = SESSION_TYPE_RENDER_KIND.get(session_type, "dialogue")
    label_human = SESSION_TYPE_LABEL.get(session_type, session_type)

    def _wrapped_ok(content):
        if isinstance(content, dict):
            content.setdefault("kind", render_kind)
            content["session_type"] = session_type
            content["render_kind"] = render_kind
            content["label"] = label_human
        on_success(content)

    # Révision : réutilise le pipeline de quiz de révision (alimenté par les erreurs
    # passées ET les cartes SR dues — pont SR → séance, 2e vague Assimil).
    if render_kind == "revision":
        from llm.prompts import build_lang_revision_quiz_prompt
        from llm.schema_json import parse_session_revision
        prompt = build_lang_revision_quiz_prompt(language, weak_points or [], due_cards or [])
        return _run_json_async(
            "lang_revision_quiz", prompt, parse_session_revision, _wrapped_ok, on_error, model
        )

    builder = LANG_SESSION_PROMPT_BUILDERS.get(session_type)
    parser = LANG_CONTENT_PARSERS.get(render_kind)
    if builder is None or parser is None:
        on_error(f"type de session inconnu : {session_type}")
        return
    prompt = builder(language, profile, weak_points or [])
    task_label = _RENDER_KIND_TASK_LABEL.get(render_kind, "lang_content_dialogue")
    return _run_json_async(task_label, prompt, parser, _wrapped_ok, on_error, model)


# ── Module langue — méthode « feuilleton » ────────────────────────────────────
# Trois appels étroits par épisode (texte, glossaire, notes + point), plus la
# bible, l'arc et l'analyse hebdomadaire. Tous en tâche de fond : aucune séance
# ne les attend (services/lang_episodes.py). `params` est construit par le
# service ; `on_metrics` reçoit les mesures réelles de chaque appel (G19).

def generate_lang_story_bible_async(params: dict, on_success, on_error, on_metrics=None, model: str = "") -> None:
    from llm.prompts import build_lang_story_bible_prompt
    from llm.schema_json import parse_lang_story_bible
    return _run_json_async(
        "lang_story_bible", build_lang_story_bible_prompt(params), parse_lang_story_bible,
        on_success, on_error, model, on_metrics=on_metrics,
        system_lang=params.get("explain_lang"),
    )


def generate_lang_story_arc_async(params: dict, on_success, on_error, on_metrics=None, model: str = "") -> None:
    from llm.prompts import build_lang_story_arc_prompt
    from llm.schema_json import parse_lang_story_arc
    return _run_json_async(
        "lang_story_arc", build_lang_story_arc_prompt(params), parse_lang_story_arc,
        on_success, on_error, model, on_metrics=on_metrics,
        system_lang=params.get("explain_lang"),
    )


def generate_lang_episode_text_async(params: dict, on_success, on_error, on_metrics=None, model: str = "") -> None:
    """`params["task"]` choisit le budget : `lang_episode_text_hanzi` pour le
    mandarin (les jetons doublent presque la sortie)."""
    from llm.prompts import build_lang_episode_text_prompt
    from llm.schema_json import parse_lang_episode_text
    label = params.get("task") or "lang_episode_text"
    return _run_json_async(
        label, build_lang_episode_text_prompt(params), parse_lang_episode_text,
        on_success, on_error, model, on_metrics=on_metrics,
        system_lang=params.get("explain_lang"),
    )


def generate_lang_episode_glossary_async(params: dict, on_success, on_error, on_metrics=None, model: str = "") -> None:
    """`params["pron"]` (langues latines) : chaque entrée porte aussi sa
    prononciation, d'où un budget de sortie plus large.

    Le nombre d'entrées est imposé au DÉCODAGE (schéma JSON, une entrée par mot
    demandé) : en simple mode JSON, gemma4:e4b refermait la liste après une
    seule entrée — à chaque appel, sur certains textes (banc du 2026-10-07)."""
    from llm.prompts import build_lang_episode_glossary_prompt
    from llm.schema_json import lang_episode_glossary_schema, parse_lang_episode_glossary
    pron = bool(params.get("pron"))
    label = "lang_episode_glossary_pron" if pron else "lang_episode_glossary"
    return _run_json_async(
        label, build_lang_episode_glossary_prompt(params), lambda raw: parse_lang_episode_glossary(raw, pron=pron),
        on_success, on_error, model, on_metrics=on_metrics,
        system_lang=params.get("explain_lang"),
        json_schema=lang_episode_glossary_schema(len(params.get("words") or []), pron),
    )


def generate_lang_episode_notes_point_async(params: dict, on_success, on_error, on_metrics=None, model: str = "") -> None:
    from llm.prompts import build_lang_episode_notes_point_prompt
    from llm.schema_json import parse_lang_episode_notes_point
    return _run_json_async(
        "lang_episode_notes_point", build_lang_episode_notes_point_prompt(params),
        parse_lang_episode_notes_point, on_success, on_error, model, on_metrics=on_metrics,
        system_lang=params.get("explain_lang"),
    )


def generate_lang_point_lesson_async(params: dict, on_success, on_error, on_metrics=None, model: str = "") -> None:
    from llm.prompts import build_lang_point_lesson_prompt
    from llm.schema_json import parse_lang_point_lesson
    return _run_json_async(
        "lang_point_lesson", build_lang_point_lesson_prompt(params), parse_lang_point_lesson,
        on_success, on_error, model, on_metrics=on_metrics,
        system_lang=params.get("explain_lang"),
    )


def generate_lang_writing_feedback_async(params: dict, on_success, on_error, on_metrics=None, model: str = "") -> None:
    from llm.prompts import build_lang_writing_feedback_prompt
    from llm.schema_json import parse_lang_writing_feedback
    return _run_json_async(
        "lang_writing_feedback", build_lang_writing_feedback_prompt(params), parse_lang_writing_feedback,
        on_success, on_error, model, on_metrics=on_metrics,
        system_lang=params.get("explain_lang"),
    )


def generate_lang_episode_hook_async(params: dict, on_success, on_error, on_metrics=None, model: str = "") -> None:
    from llm.prompts import build_lang_episode_hook_prompt
    from llm.schema_json import parse_lang_episode_hook
    return _run_json_async(
        "lang_episode_hook", build_lang_episode_hook_prompt(params), parse_lang_episode_hook,
        on_success, on_error, model, on_metrics=on_metrics,
        system_lang=params.get("explain_lang"),
    )


def generate_lang_weekly_analysis_async(params: dict, on_success, on_error, on_metrics=None, model: str = "") -> None:
    from llm.prompts import build_lang_weekly_analysis_prompt
    from llm.schema_json import parse_lang_weekly_analysis
    return _run_json_async(
        "lang_weekly_analysis", build_lang_weekly_analysis_prompt(params), parse_lang_weekly_analysis,
        on_success, on_error, model, on_metrics=on_metrics,
        system_lang=params.get("explain_lang"),
    )


def _images_for(model: str, image_paths: list[str] | None) -> list[str]:
    """Les images d'une tâche, si le modèle qui va la traiter les voit.

    Un modèle sans vision (`supports_images=False`, le palier minuscule) reçoit
    le texte seul, décidé AVANT l'appel : sinon la première tentative, image
    jointe, échouait — une génération perdue, des minutes sur la machine visée —
    avant le repli texte. Le fichier n'est même pas relu."""
    if not image_paths:
        return []
    from services.llm_models import profile

    if not profile(model or _active_model()).supports_images:
        logger.debug("Image de page écartée : le modèle %s ne lit pas les images", model or _active_model())
        return []
    return _load_ollama_images(image_paths)


def _load_ollama_images(image_paths: list[str]) -> list[str]:
    images: list[str] = []
    for raw_path in image_paths[:4]:
        try:
            path = Path(str(raw_path)).expanduser()
            if not path.exists() or not path.is_file():
                logger.debug("Image LLM ignorée, fichier absent: %s", path)
                continue
            images.append(base64.b64encode(path.read_bytes()).decode("ascii"))
        except Exception as exc:
            logger.debug("Image LLM ignorée %s: %s", raw_path, exc)
    return images


# ── Brainstorming — chat libre + RAG sur la base utilisateur ──────────────────

def decide_brainstorm_search_async(
    history: list[dict],
    user_message: str,
    on_success,
    on_error,
    model: str = "",
    scope: dict | None = None,
    languages: list[str] | None = None,
) -> None:
    """Décide s'il faut fouiller la base de l'utilisateur (JSON court {search, queries, languages}).

    ``scope`` : dossier auquel la discussion est liée (cf. services/brainstorm._scope).
    ``languages`` : noms des langues qu'il a commencées dans le module Langues."""
    from llm.prompts import build_brainstorm_search_decide_prompt
    from llm.schema_json import parse_brainstorm_search_decision
    prompt = build_brainstorm_search_decide_prompt(history, user_message, scope, languages)
    return _run_json_async(
        "brainstorm_search_decide", prompt, parse_brainstorm_search_decision,
        on_success, on_error, model,
    )


def answer_brainstorm_async(
    context: dict,
    on_success,
    on_error,
    model: str = "",
) -> None:
    """Réponse conversationnelle (texte libre) avec mémoire de la discussion + sources DB."""
    from llm.prompts import build_brainstorm_answer_prompt
    prompt = build_brainstorm_answer_prompt(
        summary=context.get("summary") or "",
        history=context.get("history") or [],
        user_message=context.get("user_message") or "",
        sources=context.get("sources") or [],
        scope=context.get("scope"),
        languages_checked=bool(context.get("languages_checked")),
    )
    return _run_text_async("brainstorm_answer", prompt, on_success, on_error, model)


def summarize_brainstorm_async(
    previous_summary: str,
    new_messages: list[dict],
    on_success,
    on_error,
    model: str = "",
) -> None:
    """Met à jour le résumé glissant d'une discussion (mémoire longue compactée)."""
    from llm.prompts import build_brainstorm_summary_prompt
    prompt = build_brainstorm_summary_prompt(previous_summary, new_messages)
    return _run_text_async("brainstorm_summary", prompt, on_success, on_error, model)
