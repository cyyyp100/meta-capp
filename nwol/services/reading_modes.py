# services/reading_modes.py — Les modes de lecture (lot D)
#
# LA lecture de `config/settings.READING_MODES` : le mode courant (préférence
# `reading_mode`), ce qu'en reçoit le frontend, le journal d'une séance et son
# poids sur le profil. Aucun autre module ne compare un nom de mode : il lit les
# drapeaux du mode (`questions`, `spontaneous`…).
from __future__ import annotations

import logging
from datetime import datetime, timezone

from config.settings import (
    ASSISTANT_DEFAULT_MODE,
    READING_MODE_DEFAULT,
    READING_MODES,
    READING_MODES_VISIBLE,
    ReadingMode,
)
from db import reading_modes as store
from services import preferences

logger = logging.getLogger("services.reading_modes")

__all__ = ["current", "get", "catalogue", "record", "session_weight", "submode"]


def get(key: str | None) -> ReadingMode:
    """Le mode nommé ; un nom inconnu (base ancienne, réglage disparu) vaut le
    mode par défaut."""
    return READING_MODES.get(str(key or ""), READING_MODES[READING_MODE_DEFAULT])


def current() -> ReadingMode:
    """Le mode réglé pour toute l'appli."""
    return get(preferences.get_preferences().get("reading_mode"))


def submode() -> str:
    """Le sous-mode de Clikoda mémorisé, s'il est permis dans le mode courant."""
    mode = current()
    chosen = preferences.get_preferences().get("assistant_submode") or ASSISTANT_DEFAULT_MODE
    if not mode.submodes:
        return ""
    return chosen if chosen in mode.submodes else ASSISTANT_DEFAULT_MODE


def catalogue() -> dict:
    """Ce que le frontend lit des modes : leurs drapeaux, ceux qu'on propose,
    le mode courant et le sous-mode mémorisé. Le frontend ne connaît aucun nom
    de mode en dur."""
    mode = current()
    return {
        "modes": {
            key: {
                "entry_sas": m.entry_sas,
                "exit_sas": m.exit_sas,
                "questions": m.questions,
                "spontaneous": m.spontaneous,
                "auto_flashcards": m.auto_flashcards,
                "submodes": list(m.submodes),
                "intensive": m.intensive,
            }
            for key, m in READING_MODES.items()
            if key in READING_MODES_VISIBLE
        },
        "visible": list(READING_MODES_VISIBLE),
        "current": mode.key,
        "submode": submode(),
    }


def record(session_id: int | None, mode: ReadingMode | None = None) -> None:
    """Note le mode de la séance (à son ouverture, puis à chaque changement)."""
    if session_id is None:
        return
    store.record_mode(int(session_id), (mode or current()).key)


def _parse(value) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def _local_to_utc(value) -> datetime | None:
    """`ended_at` est écrit à l'heure locale (`db.sessions.end_session`), le
    journal des modes en UTC (`datetime('now')` de SQLite) : on ramène la fin
    en UTC naïve avant de soustraire."""
    at = _parse(value)
    if at is None:
        return None
    if at.tzinfo is None:
        at = at.astimezone()  # naïve = heure locale
    return at.astimezone(timezone.utc).replace(tzinfo=None)


def session_weight(session_id: int) -> tuple[float, bool]:
    """Le poids de la séance sur le profil, et si elle compte dans
    `sessions_count` — au prorata du temps passé dans chaque mode.

    Une séance sans journal (lue avant les modes, ou dont l'ouverture n'a pas
    été notée) pèse selon son mode courant. Elle compte si la moitié au moins
    de son temps a été lue dans un mode qui compte : une séance surtout en
    Lecture ne ralentit pas ce qu'apprennent les séances d'Étude."""
    log = store.session_mode_log(int(session_id))
    changes = [(get(mode), _parse(at)) for mode, at in log["changes"]]
    changes = [(mode, at) for mode, at in changes if at is not None]
    if not changes:
        mode = get(log["mode"])
        return mode.profile_weight, mode.counts_as_session
    end = _local_to_utc(log["ended_at"]) or datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    spans = []
    for index, (mode, at) in enumerate(changes):
        until = changes[index + 1][1] if index + 1 < len(changes) else end
        spans.append((mode, max(0.0, (until - at).total_seconds())))
    total = sum(seconds for _mode, seconds in spans)
    if total <= 0:
        mode = changes[-1][0]
        return mode.profile_weight, mode.counts_as_session
    weight = sum(mode.profile_weight * seconds for mode, seconds in spans) / total
    counting = sum(seconds for mode, seconds in spans if mode.counts_as_session) / total
    return weight, counting >= 0.5
