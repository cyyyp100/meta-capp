# server/routers/data.py — Sauvegarde/restauration des données utilisateur.
#
# L'import prend le fichier en corps brut (application/octet-stream) : pas de
# dépendance multipart, et le frontend envoie simplement le File lu en bytes.
from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from i18n import t
from server.security import import_path_allowed
from services import data_export

router = APIRouter(prefix="/data", tags=["data"])


def _serve_then_cleanup(path: str, media_type: str) -> FileResponse:
    def _cleanup() -> None:
        try:
            os.unlink(path)
            os.rmdir(Path(path).parent)
        except OSError:
            pass

    return FileResponse(
        path,
        media_type=media_type,
        filename=Path(path).name,
        background=BackgroundTask(_cleanup),
    )


def _refused(exc: data_export.RestoreRefused) -> JSONResponse:
    """Le texte vient de la clé, jamais de l'exception (CodeQL
    py/stack-trace-exposure) : rien de ce qu'elle porte ne sort. Une sauvegarde
    plus récente est un état connu, pas un fichier abîmé (B1) : 409."""
    status = 409 if isinstance(exc, data_export.BackupTooNew) else 400
    return JSONResponse({"detail": t(exc.message_key), "code": exc.code}, status_code=status)


@router.get("/export")
def export_db() -> FileResponse:
    return _serve_then_cleanup(data_export.export_db(), "application/vnd.sqlite3")


@router.get("/export-logs")
def export_logs() -> FileResponse:
    path = data_export.export_logs()
    if path is None:
        raise HTTPException(status_code=404, detail="Aucun log à exporter")
    return _serve_then_cleanup(path, "application/zip")


@router.post("/import", response_model=None)
async def import_db(request: Request) -> dict | JSONResponse:
    # Lu par morceaux et borné : un corps démesuré est refusé sans être gardé
    # en mémoire en entier.
    content = bytearray()
    async for chunk in request.stream():
        content += chunk
        if len(content) > data_export.MAX_IMPORT_BYTES:
            return _refused(data_export.RestoreRefused("backup_size", "data.import_size"))
    try:
        # Vérifier, migrer et recopier une base prend du temps (B3) : hors de
        # la boucle d'événements, que le reste de l'API continue de servir.
        return await run_in_threadpool(data_export.import_db, content, path_allowed=import_path_allowed)
    except data_export.RestoreRefused as exc:
        return _refused(exc)


class PurgeBody(BaseModel):
    confirm: str


@router.post("/purge")
def purge(body: PurgeBody) -> dict:
    # Action destructive : confirmation textuelle exacte exigée (anti-clic malheureux
    # et anti-CSRF de seconde ligne, en plus des gardes S1).
    if body.confirm != "EFFACER":
        raise HTTPException(status_code=400, detail='Confirmation attendue : "EFFACER"')
    return data_export.purge_all_data()
