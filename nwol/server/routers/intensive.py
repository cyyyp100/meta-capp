# server/routers/intensive.py — Le mode Intensif (lot G)
#
# La politique vit dans services/intensive.py ; ici, seulement la forme HTTP.
# Les questions et la validation passent par le WebSocket du lecteur
# (`intensive_question`, `intensive_stuck`).
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from services import intensive

router = APIRouter(prefix="/intensive", tags=["intensive"])


class StartBody(BaseModel):
    page: int = Field(ge=1, le=100_000)


def _call(fn, *args):
    try:
        return fn(*args)
    except intensive.IntensiveError:
        raise HTTPException(status_code=404, detail="Document sans mode Intensif")


@router.get("/{doc_id}")
def read_state(doc_id: int) -> dict:
    """Où en est l'Intensif : unité courante, page débloquée, pages validées."""
    return _call(intensive.state, doc_id)


@router.get("/{doc_id}/page/{page}/units")
def read_units(doc_id: int, page: int) -> dict:
    """Les unités d'une page et leur statut (voile, barre de progression)."""
    return {"units": _call(intensive.page_view, doc_id, page)}


@router.post("/{doc_id}/start")
def start_at(doc_id: int, body: StartBody) -> dict:
    """« Commencer à un chapitre » : l'Intensif reprend à cette page."""
    return _call(intensive.set_start, doc_id, body.page)
