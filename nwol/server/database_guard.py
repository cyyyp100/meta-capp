# server/database_guard.py — Quand la base est refusée, l'API se tait.
#
# Garde de version (B1) : une base écrite par une version plus récente de
# Meta-Capp n'est jamais modifiée. `db.get_connection` la refuse déjà à chaque
# ouverture ; ce middleware ferme l'API en amont, pour qu'aucune route ne
# commence un travail (lecture d'un PDF, rendu d'une page, appel à Ollama) avant
# de buter sur la base. Le serveur reste debout : c'est lui qui sert l'écran
# « Mets à jour Meta-Capp » (frontend/src/features/shell/DatabaseGate.tsx).
from __future__ import annotations

import json

from fastapi import Request
from fastapi.responses import JSONResponse

import db
from db import DatabaseUnavailable
from i18n import t

# Ce que l'écran de refus interroge : la sonde de démarrage de la coque
# (`/api/health`, sans nonce), l'état de la base (avec nonce), et la preuve
# d'identité qu'un second lancement demande avant de rouvrir l'instance (B4).
OPEN_PATHS = frozenset({"/api/health", "/api/health/database", "/api/health/instance"})

# Code de fermeture d'un WebSocket refusé, sur le modèle du 4403 de LocalOnlyGuard.
WS_REFUSED = 4503


def refusal_body(reason: DatabaseUnavailable) -> dict:
    return {"detail": t(reason.message_key), "code": reason.code}


async def database_unavailable(_request: Request, exc: Exception) -> JSONResponse:
    """Une route qui aurait échappé au middleware et buté sur la base."""
    reason = exc if isinstance(exc, DatabaseUnavailable) else DatabaseUnavailable()
    return JSONResponse(refusal_body(reason), status_code=503, headers={"Cache-Control": "no-store"})


class DatabaseGuard:
    """Middleware ASGI pur, HTTP et WebSocket, comme `security.LocalOnlyGuard`."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] in ("http", "websocket"):
            path = scope.get("path") or ""
            if path.startswith("/api") and path not in OPEN_PATHS:
                reason = db.refusal()
                if reason is not None:
                    await _refuse(scope, receive, send, reason)
                    return
        await self.app(scope, receive, send)


async def _refuse(scope, receive, send, reason: DatabaseUnavailable) -> None:
    if scope["type"] == "websocket":
        # Refus de la poignée de main, avant tout accept (uvicorn répond 403).
        await receive()
        await send({"type": "websocket.close", "code": WS_REFUSED})
        return
    body = json.dumps(refusal_body(reason)).encode()
    await send({
        "type": "http.response.start",
        "status": 503,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            (b"cache-control", b"no-store"),
        ],
    })
    await send({"type": "http.response.body", "body": body})
