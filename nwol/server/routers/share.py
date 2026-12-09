# server/routers/share.py — Partager une carte en image ou en PDF (lot D, D6).
#
# Rien ne part sur le réseau : la carte est dessinée ici (services/share.py),
# montrée en aperçu, puis copiée par l'interface ou enregistrée dans
# Téléchargements/Meta-Capp. Le routeur ne fait que borner et transmettre.
from __future__ import annotations

import base64
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from i18n import current_lang
from services import share

router = APIRouter(prefix="/share", tags=["share"])

_STATUS = {"kind": 400, "empty": 400, "format": 400, "card": 404, "unknown": 404, "exists": 409}
# Un champ envoyé au plus (le service le coupe ensuite à SHARE_FIELD_MAX_CHARS) :
# la requête elle-même reste bornée.
_FIELD = Field(default=None, max_length=8000)


class CardPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str | None = _FIELD
    user_answer: str | None = _FIELD
    answer: str | None = _FIELD
    feedback: str | None = _FIELD
    sentence: str | None = _FIELD
    original: str | None = _FIELD
    correction: str | None = _FIELD
    explanation: str | None = _FIELD
    card_id: int | None = None


class CardBody(BaseModel):
    kind: str = Field(max_length=32)
    payload: CardPayload = Field(default_factory=CardPayload)
    format: Literal["png", "pdf"] = "png"


class RevealBody(BaseModel):
    token: str = Field(min_length=8, max_length=64)


def _fail(exc: share.ShareError) -> HTTPException:
    return HTTPException(status_code=_STATUS.get(exc.code, 400), detail=exc.code)


@router.post("/render")
def render(body: CardBody) -> dict:
    """L'aperçu exact de la carte (PNG en data URI) et son texte à copier."""
    try:
        data, mime, content = share.render(body.kind, body.payload.model_dump(), "png", current_lang())
    except share.ShareError as exc:
        raise _fail(exc) from exc
    return {
        "data_uri": f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}",
        "text": content["text"],
        "title": content["title"],
    }


@router.post("/save")
def save(body: CardBody) -> dict:
    """Écrit la carte dans Téléchargements/Meta-Capp (jamais d'écrasement)."""
    try:
        return share.save(body.kind, body.payload.model_dump(), body.format, current_lang())
    except share.ShareError as exc:
        raise _fail(exc) from exc


@router.post("/reveal")
def reveal(body: RevealBody) -> dict:
    """Montre dans le Finder (l'Explorateur) un fichier QUE nous venons d'écrire."""
    try:
        return share.reveal(body.token)
    except share.ShareError as exc:
        raise _fail(exc) from exc
