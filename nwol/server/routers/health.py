# server/routers/health.py
from __future__ import annotations

from fastapi import APIRouter

import db
from server import security
from server.config import APP_VERSION
from services.updates import RELEASES_PAGE

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict:
    # Sans nonce (sonde de démarrage de la coque) : rien de plus que la version.
    return {"status": "ok", "version": APP_VERSION}


@router.get("/health/instance")
def instance_proof(challenge: str = "") -> dict:
    """Preuve d'identité (B4) : `HMAC(nonce, défi)`.

    Un second lancement ne présente son nonce qu'à une instance qui a prouvé le
    connaître : un programme d'un autre compte qui tiendrait le port ne le
    reçoit pas, et sa page ne s'ouvre pas dans la fenêtre. Sans nonce et sans
    base, comme `/health` : une instance dont la base est refusée doit pouvoir
    être rouverte."""
    return {"proof": security.instance_proof(challenge)}


@router.get("/health/database")
def database_state() -> dict:
    """La base sert-elle ? Sinon, pourquoi (B1) : de quoi peindre l'écran
    « Mets à jour Meta-Capp ». Exige le nonce, comme le reste de l'API.

    `download_url` est TOUJOURS la constante `RELEASES_PAGE`, comme dans
    `services/updates` : aucune adresse ne vient d'ailleurs que du binaire."""
    reason = db.refusal()
    if reason is None:
        return {"state": "ok"}
    state = reason.describe()
    if isinstance(reason, db.DatabaseTooNew):
        state["download_url"] = RELEASES_PAGE
    return state
