# db/intensive.py — Unités de lecture et progression du mode Intensif (v50, lot G)
from __future__ import annotations

import json

from db import get_connection


def cached_units(content_hash: str, page: int, version: int) -> list[dict] | None:
    """Les unités en cache d'une page, ou None (absentes, ou d'un autre découpage)."""
    row = get_connection().execute(
        "SELECT version, units_json FROM reading_units WHERE content_hash=? AND page=?",
        (content_hash, int(page)),
    ).fetchone()
    if row is None or int(row["version"]) != int(version):
        return None
    try:
        units = json.loads(row["units_json"])
    except ValueError:
        return None
    return units if isinstance(units, list) else None


def store_units(content_hash: str, page: int, version: int, units: list[dict]) -> None:
    conn = get_connection()
    with conn:
        conn.execute(
            """INSERT INTO reading_units (content_hash, page, version, units_json) VALUES (?, ?, ?, ?)
               ON CONFLICT(content_hash, page) DO UPDATE SET version=excluded.version, units_json=excluded.units_json""",
            (content_hash, int(page), int(version), json.dumps(units, ensure_ascii=False)),
        )


def progress(document_id: int) -> list[dict]:
    rows = get_connection().execute(
        "SELECT page, rank, status, content_hash, page_hash FROM intensive_progress WHERE document_id=? ORDER BY page, rank",
        (int(document_id),),
    ).fetchall()
    return [dict(row) for row in rows]


def set_unit(document_id: int, page: int, rank: int, status: str, content_hash: str | None, page_hash: str) -> None:
    """Valide une unité ; une unité déjà « valid » ne redescend pas en « review »."""
    conn = get_connection()
    with conn:
        conn.execute(
            """INSERT INTO intensive_progress (document_id, page, rank, status, content_hash, page_hash)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(document_id, page, rank) DO UPDATE SET
                 status = CASE WHEN intensive_progress.status = 'valid' THEN 'valid' ELSE excluded.status END,
                 content_hash = excluded.content_hash, page_hash = excluded.page_hash,
                 updated_at = datetime('now')""",
            (int(document_id), int(page), int(rank), status, content_hash, page_hash),
        )


def drop_page(document_id: int, page: int) -> None:
    conn = get_connection()
    with conn:
        conn.execute("DELETE FROM intensive_progress WHERE document_id=? AND page=?", (int(document_id), int(page)))


def refresh_content_hash(document_id: int, page: int, content_hash: str | None) -> None:
    conn = get_connection()
    with conn:
        conn.execute(
            "UPDATE intensive_progress SET content_hash=? WHERE document_id=? AND page=?",
            (content_hash, int(document_id), int(page)),
        )


def start_page(document_id: int) -> int:
    row = get_connection().execute(
        "SELECT start_page FROM intensive_documents WHERE document_id=?", (int(document_id),)
    ).fetchone()
    return int(row["start_page"]) if row else 1


def set_start_page(document_id: int, page: int) -> None:
    conn = get_connection()
    with conn:
        conn.execute(
            """INSERT INTO intensive_documents (document_id, start_page) VALUES (?, ?)
               ON CONFLICT(document_id) DO UPDATE SET start_page=excluded.start_page, updated_at=datetime('now')""",
            (int(document_id), int(page)),
        )
