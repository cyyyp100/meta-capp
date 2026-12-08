# services/question_flags.py — « Question incorrecte » (lot B, B7)
#
# L'élève signale une question de Clikoda comme fausse (bonne réponse hors des
# propositions, énoncé ambigu, explication erronée). Tout ce qu'elle a produit
# s'efface : la question et ses réponses (la séance ne les compte plus), et la
# carte automatique qu'elle a créée, si l'élève ne l'a pas modifiée depuis.
# L'effet sur les jauges est annulé par le lecteur, qui l'a mesuré
# (`services.session.LiveGauges.revert`). Rien ne sort de la machine : le
# signalement n'est envoyé nulle part.
from __future__ import annotations

import logging

from db.flashcards import delete_flashcard, get_flashcard
from db.questions import delete_question, get_question

logger = logging.getLogger("services.question_flags")

__all__ = ["discard_question"]


def discard_question(
    question_id: int | None,
    *,
    document_id: int,
    session_id: int | None,
    card_id: int | None = None,
    card: tuple[str, str] | None = None,
) -> dict:
    """Efface la question nommée et ce qu'elle a produit. `{question_removed,
    flashcard_removed}`.

    N'agit que sur une question de CE document et de CETTE séance (vérifié en
    base, pas seulement cru du lecteur), et sur la carte créée par elle, telle
    qu'elle a été créée : une carte que l'élève a retouchée est à lui, elle
    reste. Rejouer l'appel ne change rien de plus."""
    question_removed = False
    if question_id is not None:
        stored = get_question(int(question_id))
        if (
            stored is not None
            and stored.get("document_id") == document_id
            and (session_id is None or stored.get("session_id") in (None, session_id))
        ):
            question_removed = delete_question(int(question_id))
    flashcard_removed = False
    if card_id is not None and card is not None:
        current = get_flashcard(int(card_id))
        if (
            current is not None
            and current.get("source") == "auto"
            and current.get("document_id") == document_id
            and (str(current.get("front") or ""), str(current.get("back") or "")) == tuple(card)
        ):
            delete_flashcard(int(card_id))
            flashcard_removed = True
    logger.info(
        "Question signalée incorrecte : question %s retirée=%s, carte retirée=%s",
        question_id, question_removed, flashcard_removed,
    )
    return {"question_removed": question_removed, "flashcard_removed": flashcard_removed}
