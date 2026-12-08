# db/reading_modes.py — Le mode d'une séance de lecture et son journal (v49, lot D)
from __future__ import annotations

from db import get_connection


def record_mode(session_id: int, mode: str) -> None:
    """Le mode courant de la séance, et une ligne au journal s'il change
    (le mode d'ouverture compte comme le premier changement)."""
    conn = get_connection()
    with conn:
        exists = conn.execute("SELECT 1 FROM reading_sessions WHERE id=?", (int(session_id),)).fetchone()
        if exists is None:
            return
        conn.execute("UPDATE reading_sessions SET mode=? WHERE id=?", (mode, int(session_id)))
        last = conn.execute(
            "SELECT mode FROM reading_mode_changes WHERE session_id=? ORDER BY id DESC LIMIT 1",
            (int(session_id),),
        ).fetchone()
        if last is None or last["mode"] != mode:
            conn.execute(
                "INSERT INTO reading_mode_changes (session_id, mode) VALUES (?, ?)", (int(session_id), mode)
            )


def session_mode_log(session_id: int) -> dict:
    """`{mode, started_at, ended_at, changes: [(mode, changed_at)]}` — None
    partout pour une séance inconnue."""
    conn = get_connection()
    row = conn.execute(
        "SELECT mode, started_at, ended_at FROM reading_sessions WHERE id=?", (int(session_id),)
    ).fetchone()
    if row is None:
        return {"mode": None, "started_at": None, "ended_at": None, "changes": []}
    changes = conn.execute(
        "SELECT mode, changed_at FROM reading_mode_changes WHERE session_id=? ORDER BY id",
        (int(session_id),),
    ).fetchall()
    return {
        "mode": row["mode"],
        "started_at": row["started_at"],
        "ended_at": row["ended_at"],
        "changes": [(c["mode"], c["changed_at"]) for c in changes],
    }
