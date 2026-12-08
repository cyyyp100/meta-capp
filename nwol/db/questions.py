# db/questions.py — CRUD table questions
import json
import logging
from db import get_connection

logger = logging.getLogger("DB.questions")


def save_question(
    doc_id: int,
    scope_type: str,
    scope_label: str,
    page_start: int | None,
    page_end: int | None,
    question: dict,
    llm_model: str | None = None,
    session_id: int | None = None,
    chapter_id: int | None = None,
) -> int:
    choices = question.get("choices") or []
    choices_json = json.dumps(choices, ensure_ascii=False) if choices else None
    source_context = (
        question.get("source_context")
        or question.get("course_context")
        or question.get("context")
        or ""
    )
    source_block_id = str(question.get("source_block_id") or "").strip() or None
    conn = get_connection()
    with conn:
        cur = conn.execute(
            """INSERT INTO questions
               (document_id, session_id, chapter_id, scope_type, scope_label,
                page_start, page_end, question_type, question, source_context, source_block_id,
                choices_json, answer, llm_model)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                doc_id,
                session_id,
                chapter_id,
                scope_type,
                scope_label,
                page_start,
                page_end,
                question.get("question_type"),
                question["question"],
                str(source_context).strip()[:1800] if source_context else None,
                source_block_id,
                choices_json,
                question.get("answer") or question.get("expected_answer", ""),
                question.get("llm_model") or llm_model,
            ),
        )
    logger.info("Question sauvegardée id=%s type=%s scope='%s'", cur.lastrowid, question.get("question_type"), scope_label)
    return int(cur.lastrowid)


def save_assistant_exchange(
    doc_id: int,
    page: int,
    user_question: str,
    llm_answer: str,
    session_id: int | None = None,
    chapter_id: int | None = None,
    llm_model: str | None = None,
    scope_type: str = "assistant_follow_up",
) -> int:
    """Question libre posée à la bulle assistant + réponse LLM.

    ``scope_type`` distingue la bulle (``assistant_follow_up``) des questions de
    suivi posées dans un bloc Q&R (``qa_follow_up``). Pas de ligne ``answers``
    associée : ce n'est pas une réponse évaluée de l'utilisateur, c'est lui qui
    interroge le LLM.
    """
    return save_question(
        doc_id=doc_id,
        scope_type=scope_type,
        scope_label=f"Page {page}",
        page_start=page,
        page_end=page,
        question={
            "question_type": "open",
            "question": user_question,
            "answer": llm_answer,
        },
        llm_model=llm_model,
        session_id=session_id,
        chapter_id=chapter_id,
    )


def get_recent_assistant_exchanges(doc_id: int, limit: int = 6) -> list[dict]:
    """Derniers échanges libres avec l'assistant sur un document → ``[{question, answer}]``.

    Symétrique de :func:`save_assistant_exchange`, qui les écrivait sans que
    personne ne les relise jamais : l'historique de conversation ne vivait que
    dans l'état du WebSocket et mourait avec lui. Rouvrir un document repartait
    donc d'une mémoire vide, et reposer la même question sur la même page
    reconstruisait un prompt identique — donc, à basse température, la même
    réponse. Ordre chronologique (le plus ancien d'abord), comme l'attend
    `services.assistant.build_answer_context`.
    """
    conn = get_connection()
    rows = conn.execute(
        """SELECT question, answer FROM questions
           WHERE document_id=? AND scope_type IN ('assistant_follow_up', 'qa_follow_up')
             AND TRIM(COALESCE(answer, '')) <> ''
           ORDER BY id DESC LIMIT ?""",
        (doc_id, int(limit)),
    ).fetchall()
    return [
        {"question": row["question"] or "", "answer": row["answer"] or ""}
        for row in reversed(rows)
    ]


def count_assistant_questions(session_id: int) -> int:
    conn = get_connection()
    row = conn.execute(
        """SELECT COUNT(*) AS n FROM questions
           WHERE session_id=? AND scope_type='assistant_follow_up'""",
        (session_id,),
    ).fetchone()
    return int(row["n"]) if row else 0


def get_question(question_id: int) -> dict | None:
    """Question stockée, `choices` déjà décodé.

    Sert à l'évaluation : la réponse canonique et les propositions sont produites
    à la génération et persistées ici — les redemander au LLM au moment de
    corriger, c'est le laisser redécider de la vérité à chaque fois."""
    conn = get_connection()
    row = conn.execute("SELECT * FROM questions WHERE id=?", (int(question_id),)).fetchone()
    if row is None:
        return None
    question = dict(row)
    raw_choices = question.pop("choices_json", None)
    try:
        choices = json.loads(raw_choices) if raw_choices else []
    except (TypeError, ValueError):
        choices = []
    question["choices"] = [str(c) for c in choices] if isinstance(choices, list) else []
    return question


def delete_question(question_id: int) -> bool:
    """Supprime une question ; ses réponses partent avec elle (ON DELETE
    CASCADE), ses cartes et reformulations restent, détachées (SET NULL)."""
    conn = get_connection()
    with conn:
        cur = conn.execute("DELETE FROM questions WHERE id=?", (int(question_id),))
    return cur.rowcount > 0


def get_questions_for_scope(doc_id: int, page_start: int, page_end: int) -> list[dict]:
    conn = get_connection()
    rows = conn.execute(
        """SELECT * FROM questions
           WHERE document_id=? AND page_start=? AND page_end=?
           ORDER BY id""",
        (doc_id, page_start, page_end)
    ).fetchall()
    return [dict(r) for r in rows]
