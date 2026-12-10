# db/lang_reunions.py — Les défis « Retrouvailles » (lot J, table lang_reunions, v52).
#
# Accès brut : les mots et la progression y passent en JSON, tels quels. La
# politique — quels mots, quelles bornes, ce que voit l'interface — vit dans
# services/lang_reunion.py, qui relit ce JSON comme une entrée non fiable (une
# sauvegarde restaurée l'a peut-être écrit).
from __future__ import annotations

from db import get_connection


def get(reunion_id: int) -> dict | None:
    row = get_connection().execute("SELECT * FROM lang_reunions WHERE id=?", (int(reunion_id),)).fetchone()
    return dict(row) if row else None


def get_for_day(profile_id: int, language: str, day: str) -> dict | None:
    row = get_connection().execute(
        "SELECT * FROM lang_reunions WHERE profile_id=? AND language=? AND day=?", (profile_id, language, day)
    ).fetchone()
    return dict(row) if row else None


def create(profile_id: int, language: str, day: str, *, words_json: str, progress_json: str) -> dict | None:
    """Le défi du jour. Un seul par (profil, langue, jour) : s'il existe déjà, il
    est rendu tel quel, rien n'est écrasé."""
    conn = get_connection()
    with conn:
        conn.execute(
            """INSERT OR IGNORE INTO lang_reunions (profile_id, language, day, words_json, progress_json)
               VALUES (?, ?, ?, ?, ?)""",
            (profile_id, language, day, words_json, progress_json),
        )
    return get_for_day(profile_id, language, day)


def save(reunion_id: int, *, words_json: str, progress_json: str, done: bool) -> None:
    """La progression d'un défi ; `done` le clôt (heure de fin posée une fois)."""
    conn = get_connection()
    with conn:
        conn.execute(
            """UPDATE lang_reunions SET words_json=?, progress_json=?, status=?,
                   finished_at = CASE WHEN ? THEN COALESCE(finished_at, datetime('now')) ELSE NULL END
               WHERE id=?""",
            (words_json, progress_json, "done" if done else "playing", int(done), int(reunion_id)),
        )


def words_between(profile_id: int, language: str, since_day: str, before_day: str, *, limit: int) -> list[str]:
    """Les mots (JSON brut) des défis des jours [since_day, before_day), au plus
    `limit` défis : un par jour, sauf dans une base qui ne vient pas de l'appli."""
    rows = get_connection().execute(
        """SELECT words_json FROM lang_reunions
           WHERE profile_id=? AND language=? AND day>=? AND day<? ORDER BY day DESC LIMIT ?""",
        (profile_id, language, since_day, before_day, int(limit)),
    ).fetchall()
    return [r["words_json"] for r in rows]


def lexeme_of(profile_id: int, lexeme_id: int) -> bool:
    """Le mot `lexeme_id` est-il au lexique de ce profil ?"""
    return get_connection().execute(
        "SELECT 1 FROM lang_lexicon WHERE id=? AND profile_id=?", (int(lexeme_id), int(profile_id))
    ).fetchone() is not None


def error_of(profile_id: int, error_id: int) -> bool:
    """L'erreur `error_id` est-elle à ce profil ?"""
    return get_connection().execute(
        "SELECT 1 FROM lang_error_items WHERE id=? AND profile_id=?", (int(error_id), int(profile_id))
    ).fetchone() is not None
