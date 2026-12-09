# server/routers/flashcards.py
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from config.settings import SELECTION_CARD_FIELD_MAX_CHARS, SELECTION_CARD_MAX_CARDS, SELECTION_CARD_QUOTE_MAX_CHARS
from services import flashcard_check
from services.flashcards import (
    create_flashcard,
    create_selection_cards,
    delete_flashcards,
    find_flashcard,
    list_flashcards,
    review_flashcard,
    schedule_language_rules,
    session_start_cards,
)

router = APIRouter(prefix="/flashcards", tags=["flashcards"])


class ReviewBody(BaseModel):
    verdict: str  # "correct" | "partial" | "incorrect"


class CreateBody(BaseModel):
    front: str
    back: str
    tags: list[str] | None = None
    difficulty: int = 2
    source: str = "manual"


class FromExchangeBody(BaseModel):
    front: str
    back: str
    doc_id: int | None = None
    page: int | None = None


class SelectionProposeBody(BaseModel):
    """Le passage sélectionné : plafonné ici, pas seulement dans l'interface (B8)."""

    doc_id: int
    quote: str = Field(min_length=1, max_length=SELECTION_CARD_QUOTE_MAX_CHARS)


class SelectionCard(BaseModel):
    front: str = Field(min_length=1, max_length=SELECTION_CARD_FIELD_MAX_CHARS)
    back: str = Field(min_length=1, max_length=SELECTION_CARD_FIELD_MAX_CHARS)


class SelectionSaveBody(BaseModel):
    doc_id: int | None = None
    page: int | None = Field(default=None, ge=1)
    quote: str = Field(default="", max_length=SELECTION_CARD_QUOTE_MAX_CHARS)
    cards: list[SelectionCard] = Field(min_length=1, max_length=SELECTION_CARD_MAX_CARDS)
    # Les cartes viennent de « Clikoda propose » (relues par l'élève) : leur
    # source le dit, pour la mention IA du partage (D6).
    proposed: bool = False


@router.get("")
def list_cards(
    document_id: int | None = None,
    difficulty: int | None = None,
    tags: str | None = None,
) -> list[dict]:
    filters: dict = {}
    if document_id is not None:
        filters["document_id"] = document_id
    if difficulty is not None:
        filters["difficulty"] = difficulty
    if tags:
        filters["tags"] = tags
    return list_flashcards(**filters)


@router.get("/session-start")
def session_start(doc_id: int | None = None, limit: int = 5) -> list[dict]:
    """Cartes du warm-up de début de session (sélection par pertinence)."""
    return session_start_cards(doc_id, limit)


@router.post("")
def create(body: CreateBody) -> dict:
    """Crée une carte. `created: false` = elle existait déjà (même recto/verso
    au sens près) ; c'est alors son id qui est renvoyé, rien n'est écrit."""
    existing = find_flashcard(body.front, body.back)
    if existing is not None:
        return {"id": existing, "created": False}
    card_id = create_flashcard(
        front=body.front,
        back=body.back,
        tags=body.tags,
        difficulty=body.difficulty,
        source=body.source,
    )
    # Carte écrite à la main : Clikoda y applique en fond les règles des cartes
    # de langue (lemme, sens, prononciation). La liste suit au prochain refetch.
    if body.source == "manual":
        schedule_language_rules(card_id)
    return {"id": card_id, "created": True}


@router.post("/from-exchange")
def from_exchange(body: FromExchangeBody) -> dict:
    """Crée une flashcard AUTOPORTANTE à partir d'un échange (recto/verso bruts).

    Le LLM réécrit le recto en question autonome (remplace « selon ce texte » par
    le concept). Repli sur les textes bruts si le LLM est indisponible.

    DOUBLON : l'échange BRUT est la clé (la réécriture LLM change à chaque
    appel). Un second « + Flashcard » sur la même réponse rend la carte
    existante (`created: false`) sans même solliciter le LLM.
    """
    from services.assistant import make_flashcard
    from services.llm_bridge import run_llm_sync

    front, back = body.front, body.back
    existing = find_flashcard(front, back)
    if existing is not None:
        return {"id": existing, "front": front, "back": back, "created": False}
    card: dict | None = None
    try:
        result = run_llm_sync(
            lambda ok, err: make_flashcard(body.doc_id or 0, body.page or 1, front, back, ok, err),
        )
        if isinstance(result, dict):
            card = result
    except Exception:
        card = None

    final_front = (card or {}).get("front") or front
    final_back = (card or {}).get("back") or back
    # La réécriture peut retomber sur une carte déjà connue : le service rend
    # alors son id, et `created` doit le dire (rien n'a été écrit).
    already = find_flashcard(final_front, final_back)
    card_id = create_flashcard(
        front=final_front,
        back=final_back,
        tags=(card or {}).get("tags"),
        difficulty=(card or {}).get("difficulty") or 2,
        # Réécrite par Clikoda depuis un échange : pas une carte « manuelle »
        # (le partage y met la mention IA, D6).
        source="exchange",
        document_id=body.doc_id,
        origin=(front, back),
    )
    return {"id": card_id, "front": final_front, "back": final_back, "created": already is None}


@router.post("/from-selection/propose")
def propose_from_selection(body: SelectionProposeBody) -> dict:
    """« Clikoda propose » : une à trois cartes sur le passage sélectionné, à
    relire et modifier avant de les garder. Rien n'est enregistré ici. Modèle
    indisponible : liste vide, la carte rapide reste possible."""
    from services.assistant import propose_selection_cards
    from services.llm_bridge import run_llm_sync

    try:
        cards = run_llm_sync(lambda ok, err: propose_selection_cards(body.doc_id, body.quote, ok, err))
    except Exception:
        return {"cards": [], "error": "llm_unavailable"}
    return {"cards": [{"front": c["front"], "back": c["back"]} for c in (cards or [])]}


@router.post("/from-selection")
def create_from_selection(body: SelectionSaveBody) -> dict:
    """Garde les cartes relues par l'élève, avec le passage et sa page (B8).
    Une carte déjà connue n'est pas recréée (`created: false`)."""
    try:
        cards = create_selection_cards(
            body.doc_id, body.page, body.quote, [card.model_dump() for card in body.cards],
            proposed=body.proposed,
        )
    except ValueError:
        raise HTTPException(status_code=422, detail="Carte vide ou trop longue")
    return {"cards": cards}


@router.get("/suggestions")
def suggestions() -> list[dict]:
    """Corrections proposées par la relecture hebdomadaire, en attente."""
    return flashcard_check.suggestions()


@router.post("/{card_id}/suggestion/accept")
def accept_suggestion(card_id: int) -> dict:
    try:
        return flashcard_check.accept(card_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Aucune correction en attente pour cette carte")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/{card_id}/suggestion/dismiss")
def dismiss_suggestion(card_id: int) -> dict:
    try:
        flashcard_check.dismiss(card_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Aucune correction en attente pour cette carte")
    return {"ok": True}


@router.post("/{card_id}/review")
def review(card_id: int, body: ReviewBody) -> dict:
    review_flashcard(card_id, body.verdict)
    return {"ok": True}


@router.delete("/{card_id}")
def delete(card_id: int) -> dict:
    removed = delete_flashcards([card_id])
    return {"removed": removed}
