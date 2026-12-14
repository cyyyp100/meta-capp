# server/app.py — Factory de l'application FastAPI.
from __future__ import annotations

import logging
import mimetypes
import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from db import DatabaseUnavailable
from i18n import t
from pdf_viewer.engine import PdfiumBusy
from server import security
from server.config import APP_VERSION, DEV_ORIGINS, FRONTEND_DIST
from server.database_guard import DatabaseGuard, database_unavailable
from server.routers import (
    about,
    annotations,
    brainstorming,
    data,
    flashcards,
    health,
    highlights,
    intensive,
    lang,
    library,
    llm,
    onboarding,
    preferences,
    progress,
    quiz,
    reading,
    session,
    share,
    shell,
    stats,
    updates,
)
from services.library import DocumentFileMissing

logger = logging.getLogger("server")


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    # Garde « autre compte » (Linux, B4) : la table des sockets montre-t-elle nos
    # connexions ? Sondé AVANT de servir, quand aucun autre compte n'attend son
    # résultat — sondée au moment d'une attaque, elle pouvait être empêchée.
    from utils import loopback_owner

    loopback_owner.lists_own_sockets()
    # Initialisation DB (idempotente) au démarrage, comme NWoLApp.__init__.
    from db.schema import initialize_schema

    try:
        initialize_schema()
    except DatabaseUnavailable:
        # Base refusée (B1 : écrite par une version plus récente). Le serveur
        # démarre quand même, pour que l'interface dise pourquoi, mais SANS
        # aucune des étapes qui suivent : toutes lisent ou écrivent la base.
        # `DatabaseGuard` répond pour elle à chaque requête.
        logger.warning("Serveur Meta-Capp prêt (v%s), sans base de données.", APP_VERSION)
        yield
        return
    # Chaque étape qui suit lit des données que l'utilisateur a pu restaurer
    # depuis n'importe où (B3) : une étape qui échoue est journalisée, et le
    # serveur démarre quand même. Sinon l'application ne s'ouvrait plus du tout,
    # et ni « Tout effacer » ni une autre restauration n'étaient possibles.
    # Restaure la langue choisie : elle pilote l'i18n backend ET les prompts LLM.
    _startup_step("langue", preferences.apply_stored_lang)
    # Une visite guidée ne survit pas à un redémarrage : un document de
    # démonstration encore prêté est le résidu d'une fenêtre fermée en plein
    # milieu, et il n'a rien à faire dans la bibliothèque de quelqu'un.
    from services.onboarding import reconcile_demo_document

    _startup_step("document de démonstration", reconcile_demo_document)
    # Module langues : programmes et registres réinjectés s'ils ont changé
    # (D23), épisodes interrompus en pleine génération remis en file (G20).
    from services.lang_runs import on_startup as lang_on_startup

    _startup_step("module langues", lang_on_startup)
    # Quel modèle fait tourner Clikoda (préférence + ce qu'Ollama a en magasin +
    # la RAM de la machine), journalisé, puis son débit RÉEL sur cette machine —
    # c'est lui qui dimensionne les budgets temps de toutes les générations
    # (llm/throughput). En thread : une requête HTTP vers Ollama, qui peut être
    # éteint, n'a rien à faire dans le chemin de démarrage.
    from services.llm_models import refresh_active

    # Lectures quittées en fermant le logiciel : closes ICI, avant la première
    # requête (aucun lecteur n'y est rattaché), puis finalisées comme un sas de
    # sortie passé — le bilan de Clikoda passe par le LLM, en travail de fond.
    # Importées ICI pour que les tests puissent remplacer la seconde
    # (tests/conftest.py).
    from services.session import close_abandoned_sessions, finalize_pending_sessions

    _startup_step("séances abandonnées", close_abandoned_sessions)
    # Relecture hebdomadaire des flashcards (services/flashcard_check), en
    # travail de fond après les bilans. Importée ICI pour que les tests
    # puissent la remplacer (tests/conftest.py).
    from services.flashcard_check import run_if_due as check_flashcards_if_due

    def _llm_startup() -> None:
        # Le calibrage d'abord : il fixe le modèle (le choix automatique écarte
        # un modèle trop lent) et les budgets. Le premier bilan partait avant
        # lui, sur un gemma4:12b que le calibrage écartait ensuite. Un calibrage
        # en échec ne prive pas les séances de leur finalisation.
        try:
            refresh_active()
        except Exception:
            logger.exception("Calibrage de Clikoda impossible au démarrage")
        finalize_pending_sessions()
        check_flashcards_if_due()

    threading.Thread(target=_llm_startup, daemon=True, name="llm-startup").start()
    # Empreinte des documents importés avant qu'elle existe : c'est elle qui
    # les reconnaîtra s'ils sont déplacés (services/relink). En thread : relire
    # chaque fichier n'a rien à faire dans le démarrage. Importée ICI et non en
    # tête de module, pour que les tests puissent la remplacer (tests/conftest.py).
    from services.relink import backfill_content_hashes

    threading.Thread(target=backfill_content_hashes, daemon=True, name="content-hash-backfill").start()
    logger.info("Serveur Meta-Capp prêt (v%s).", APP_VERSION)
    yield


def _startup_step(name: str, step) -> None:
    try:
        step()
    except Exception:
        logger.exception("Étape de démarrage en échec (%s) : le serveur démarre quand même", name)


class _SpaStaticFiles(StaticFiles):
    """Bundle React avec repli SPA.

    Les routes du client (`/reader/12`, `/stats`…) n'existent pas sur disque :
    sans repli, un rechargement de page ou un deep-link renvoie 404. On sert
    `index.html` et react-router prend le relais. Les routes `/api` sont
    déclarées avant ce mount : elles gardent la priorité, et une adresse `/api`
    INCONNUE reste un 404. Repliée elle aussi, elle répondait 200 avec la page
    HTML : un appel d'API erroné passait pour réussi, et une traversée
    (`/api/…/../../etc/passwd`) semblait aboutir."""

    async def get_response(self, path: str, scope):
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            # `path` porte le séparateur de l'OS (StaticFiles.get_path).
            if exc.status_code == 404 and path.split(os.sep, 1)[0] != "api":
                return await super().get_response("index.html", scope)
            raise


async def _unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    # S3 : réponse uniforme, la trace ne part JAMAIS au client (log serveur).
    logger.exception("Erreur non gérée sur %s %s", request.method, request.url.path)
    return JSONResponse({"error": "internal"}, status_code=500)


async def _file_missing(request: Request, exc: Exception) -> JSONResponse:
    """Fichier d'un document déplacé ou supprimé (services/library) : un état
    connu, pas une panne — 410 et un `code` que l'interface reconnaît pour
    proposer « Localiser le fichier ». Une ligne de log, sans trace. Jamais mis
    en cache : la même adresse redevient valide dès que le fichier est relié."""
    logger.info("Fichier introuvable sur %s %s : %s", request.method, request.url.path, exc)
    return JSONResponse(
        {"detail": t("library.file_missing"), "code": "file_missing"},
        status_code=410,
        headers={"Cache-Control": "no-store"},
    )


async def _pdf_busy(request: Request, exc: Exception) -> JSONResponse:
    """Verrou PDFium occupé trop longtemps par un autre document (B5,
    `pdf_viewer/engine.py`) : un état passager. 503 et `Retry-After`, jamais mis
    en cache ; le lecteur redemande l'image un peu plus tard."""
    logger.info("PDFium occupé sur %s %s", request.method, request.url.path)
    return JSONResponse(
        {"detail": t("library.pdf_busy"), "code": "pdf_busy"},
        status_code=503,
        headers={"Retry-After": "2", "Cache-Control": "no-store"},
    )


def _pin_bundle_mime_types() -> None:
    """Types MIME du bundle fixés, et non devinés par la machine.

    `StaticFiles` s'appuie sur `mimetypes`, qui lit le REGISTRE sous Windows —
    où `.js` vaut parfois `text/plain` (clé réécrite par un éditeur ou un
    installeur). Un module ES servi ainsi est refusé par le navigateur, et avec
    `nosniff` (S9, `server/security.py`) le script d'amorce aussi : l'application
    s'ouvrirait sur une page blanche chez ces utilisateurs-là seulement. Même
    sort pour le logo (`favicon.svg`, aussi la marque de la barre latérale)."""
    for mime, ext in (
        ("text/javascript", ".js"),
        ("text/javascript", ".mjs"),
        ("text/css", ".css"),
        ("image/svg+xml", ".svg"),
    ):
        mimetypes.add_type(mime, ext)


def create_app() -> FastAPI:
    # Nonce de lancement : posé par la coque desktop (env) avant création.
    env_token = os.environ.get("NWOL_LAUNCH_TOKEN")
    if env_token:
        security.set_launch_token(env_token)

    # Ni `/docs`, ni `/redoc`, ni `/openapi.json` : servis hors de `/api`, ils
    # publiaient le schéma complet de l'API sans passer par le nonce, et leurs
    # pages chargent Swagger UI / ReDoc depuis un CDN (bloqué par la CSP, donc
    # inutilisables de toute façon). Le schéma se lit dans `server/routers/`.
    app = FastAPI(
        title="Meta-Capp",
        version=APP_VERSION,
        lifespan=_lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_exception_handler(Exception, _unhandled_error)
    app.add_exception_handler(DocumentFileMissing, _file_missing)
    app.add_exception_handler(PdfiumBusy, _pdf_busy)
    app.add_exception_handler(DatabaseUnavailable, database_unavailable)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=DEV_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Base refusée (B1) : toute l'API répond 503, sauf ce que l'écran « Mets à
    # jour Meta-Capp » interroge. Sous `LocalOnlyGuard` (les gardes S1 passent
    # d'abord) et sous `SecurityHeaders` (ses réponses portent les en-têtes).
    app.add_middleware(DatabaseGuard)
    app.add_middleware(security.SecurityHeaders)
    # Ajouté en dernier -> exécuté en premier (garde la plus externe, HTTP + WS).
    app.add_middleware(security.LocalOnlyGuard)

    app.include_router(health.router, prefix="/api")
    app.include_router(stats.router, prefix="/api")
    app.include_router(flashcards.router, prefix="/api")
    app.include_router(share.router, prefix="/api")
    app.include_router(intensive.router, prefix="/api")
    app.include_router(library.router, prefix="/api")
    app.include_router(highlights.router, prefix="/api")
    app.include_router(annotations.router, prefix="/api")
    app.include_router(reading.router, prefix="/api")
    app.include_router(quiz.router, prefix="/api")
    app.include_router(session.router, prefix="/api")
    app.include_router(session.streak_router, prefix="/api")
    app.include_router(progress.router, prefix="/api")
    app.include_router(preferences.router, prefix="/api")
    app.include_router(lang.router, prefix="/api")
    app.include_router(llm.router, prefix="/api")
    app.include_router(brainstorming.router, prefix="/api")
    app.include_router(data.router, prefix="/api")
    app.include_router(updates.router, prefix="/api")
    app.include_router(onboarding.router, prefix="/api")
    app.include_router(shell.router, prefix="/api")
    app.include_router(about.router, prefix="/api")

    # En production, sert le frontend compilé depuis la même origine.
    _pin_bundle_mime_types()
    if FRONTEND_DIST.is_dir():
        app.mount("/", _SpaStaticFiles(directory=str(FRONTEND_DIST), html=True), name="frontend")
        logger.info("Frontend servi depuis %s", FRONTEND_DIST)

    return app
