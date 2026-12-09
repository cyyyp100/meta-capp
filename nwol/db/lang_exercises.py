# db/lang_exercises.py — Erreurs de langue et questions de langue du quiz (G7).
#
# Accès brut (migration v51). La politique — ce qui est une erreur réutilisable,
# quelle question en tirer — vit dans core/lang_errors.py, services/lang_errors.py
# et services/lang_quiz.py.
from __future__ import annotations

import json
from typing import Any

from db import get_connection


def _loads(raw: str | None, default: Any = None) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


# ── Erreurs ──────────────────────────────────────────────────────────────────


def upsert_error(profile_id: int, language: str, *, original: str, correction: str, explanation: str,
                 sentence: str, error_type: str, source: str, source_id: int | None) -> int:
    """Une erreur relevée ; la même (passage → correction) déjà vue gagne une occurrence."""
    conn = get_connection()
    with conn:
        conn.execute(
            """INSERT INTO lang_error_items
                   (profile_id, language, original, correction, explanation, sentence, error_type, source, source_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(profile_id, original, correction) DO UPDATE SET
                   occurrences = occurrences + 1, last_seen_at = datetime('now'),
                   explanation = excluded.explanation, sentence = excluded.sentence,
                   source = excluded.source, source_id = excluded.source_id""",
            (profile_id, language, original, correction, explanation, sentence, error_type, source, source_id),
        )
        row = conn.execute(
            "SELECT id FROM lang_error_items WHERE profile_id=? AND original=? AND correction=?",
            (profile_id, original, correction),
        ).fetchone()
    return int(row["id"])


def list_errors(profile_id: int, *, limit: int) -> list[dict]:
    """Les erreurs à retravailler d'abord : les moins réussies en quiz, puis les
    plus fréquentes, puis les plus récentes."""
    rows = get_connection().execute(
        """SELECT * FROM lang_error_items WHERE profile_id=?
           ORDER BY (quiz_right - quiz_wrong) ASC, occurrences DESC, last_seen_at DESC, id DESC LIMIT ?""",
        (profile_id, int(limit)),
    ).fetchall()
    return [dict(r) for r in rows]


def bump_error_quiz(error_id: int, *, right: bool) -> None:
    """Une erreur servie en quiz : réussie, elle recule dans la file ; ratée, elle revient plus vite."""
    conn = get_connection()
    with conn:
        conn.execute(
            """UPDATE lang_error_items SET quiz_served = quiz_served + 1,
                   quiz_right = quiz_right + ?, quiz_wrong = quiz_wrong + ? WHERE id=?""",
            (int(right), int(not right), int(error_id)),
        )


# ── Questions de langue du quiz ──────────────────────────────────────────────


def upsert_quiz_item(profile_id: int, language: str, *, source_ref: str, kind: str, question_type: str,
                     question: str, choices: list[str] | None, answer: str) -> int:
    """Une question de langue, à identifiant STABLE par source (`source_ref`)."""
    conn = get_connection()
    with conn:
        conn.execute(
            """INSERT INTO lang_quiz_items
                   (profile_id, language, source_ref, kind, question_type, question, choices_json, answer)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(profile_id, source_ref) DO UPDATE SET
                   kind = excluded.kind, question_type = excluded.question_type, question = excluded.question,
                   choices_json = excluded.choices_json, answer = excluded.answer""",
            (profile_id, language, source_ref, kind, question_type, question,
             json.dumps(choices, ensure_ascii=False) if choices is not None else None, answer),
        )
        row = conn.execute(
            "SELECT id FROM lang_quiz_items WHERE profile_id=? AND source_ref=?", (profile_id, source_ref)
        ).fetchone()
    return int(row["id"])


def get_quiz_item(item_id: int) -> dict | None:
    row = get_connection().execute("SELECT * FROM lang_quiz_items WHERE id=?", (int(item_id),)).fetchone()
    if not row:
        return None
    item = dict(row)
    item["choices"] = _loads(item.pop("choices_json"), None)
    return item
