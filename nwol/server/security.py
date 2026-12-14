# server/security.py — Garde locale du serveur (S1/S2 du plan de durcissement).
#
# S1 — CSRF / DNS-rebinding vers localhost : le port 127.0.0.1:8756 n'a pas
# d'auth. Un onglet web quelconque peut tenter de POSTer dessus (CSRF) ou de le
# lire via DNS-rebinding (Host: evil.com résout vers 127.0.0.1). Défenses :
#   1. rejet de tout `Host` non-loopback (tue le DNS-rebinding) ;
#   2. rejet de tout `Origin` étranger (tue le CSRF cross-site direct) ;
#   3. nonce de lancement : la coque desktop (pywebview) génère un jeton
#      aléatoire, le passe au frontend via l'URL d'ouverture ; toute requête
#      /api doit le présenter (en-tête ou query — plus jamais un cookie, que
#      tous les ports de 127.0.0.1 se partagent, B4). Sans coque (dev), aucun
#      jeton n'est configuré et seule la garde Host/Origin s'applique ;
#   4. rejet sur /api de toute requête que le navigateur déclare venue d'un
#      autre site — ou d'un autre port de 127.0.0.1 (`FOREIGN_FETCH_SITES`) ;
#   5. sous Linux, rejet de toute connexion ouverte par un AUTRE compte de la
#      machine (`utils/loopback_owner`, B4) : 127.0.0.1 est partagé par tous
#      les comptes, et un jeton peut fuir (ligne de commande du navigateur).
#
# S2 — confinement de l'import PDF : POST /api/library/import acceptait tout
# chemin absolu ; combiné à S1 c'était une primitive de lecture de fichier.
# `import_path_allowed()` résout les liens symboliques et confine aux dossiers
# utilisateur autorisés.
#
# S9 — en-têtes de sécurité (CSP sans script inline, nosniff…) : défense en
# profondeur de l'échappement HTML du frontend (S6). Voir `SecurityHeaders`.
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from pathlib import Path

from server.config import DEV_ORIGINS, HOST, PORT
from utils import loopback_owner
from utils.paths import is_network_path

# Hôtes loopback acceptés (avec le port du serveur).
ALLOWED_HOSTS = {
    f"{HOST}:{PORT}",
    f"localhost:{PORT}",
}

# Origines acceptées : le serveur lui-même (pywebview / prod même-origine), et
# les origines Vite en dev SEULEMENT (cf. `_origin_allowed`). Les requêtes sans
# header Origin (navigation, outils locaux type curl) passent la garde Origin
# mais restent soumises au Host et au nonce.
ALLOWED_ORIGINS = {
    f"http://{HOST}:{PORT}",
    f"http://localhost:{PORT}",
}

# Route de preuve d'identité de l'instance (B4) : la coque qui la sonde ne
# présente PAS le nonce — c'est justement l'instance qui doit prouver le
# connaître (`instance_proof`).
INSTANCE_PROOF_PATH = "/api/health/instance"

# Le nonce est exigé sur /api/* sauf le health-check (sonde de démarrage de la
# coque, ne révèle aucune donnée) et la preuve d'identité.
TOKEN_EXEMPT_PATHS = {"/api/health", INSTANCE_PROOF_PATH}

TOKEN_HEADER = "x-launch-token"
TOKEN_QUERY = "lt"

# Fetch Metadata (`Sec-Fetch-Site`), posé par le navigateur et qu'aucun script ne
# peut forger. `SameSite` tient tous les ports de 127.0.0.1 pour un même site :
# une page servie par un AUTRE programme local (`http://127.0.0.1:3000`…) est
# « same-site ». Seules notre propre page (`same-origin`) et l'utilisateur
# lui-même (`none` : adresse tapée, `webbrowser.open`) passent. Absent (outil
# local, moteur ancien) : les autres gardes restent seules juges.
FOREIGN_FETCH_SITES = {"same-site", "cross-site"}

# Preuve d'identité (B4) : HMAC-SHA256 du défi, clé = le nonce, avec un
# contexte qui la distingue de tout autre usage du nonce. Le défi est un
# hexadécimal aléatoire tiré par la coque.
_PROOF_CONTEXT = b"metacapp-instance-proof-v1:"
_CHALLENGE_RE = re.compile(r"[0-9a-f]{32,128}")

_launch_token: str | None = None


def set_launch_token(token: str | None) -> None:
    """Configure le nonce de lancement (appelé par la coque desktop)."""
    global _launch_token
    _launch_token = token or None


def new_launch_token() -> str:
    return secrets.token_urlsafe(32)


def compute_instance_proof(token: str, challenge: str) -> str | None:
    """`HMAC(nonce, défi)` — calculé par l'instance, vérifié par la coque."""
    if not token or not _CHALLENGE_RE.fullmatch(challenge or ""):
        return None
    return hmac.new(token.encode(), _PROOF_CONTEXT + challenge.encode(), hashlib.sha256).hexdigest()


def instance_proof(challenge: str) -> str | None:
    """La preuve que CETTE instance connaît son nonce (None sans nonce : dev).

    Un oracle HMAC-SHA256 à clé de 256 bits ne révèle rien de la clé, et sa
    sortie ne vaut pas un nonce (`_token_matches` compare le nonce lui-même)."""
    return compute_instance_proof(_launch_token or "", challenge)


def _token_matches(candidate: str | None) -> bool:
    if not _launch_token or not candidate:
        return False
    return secrets.compare_digest(candidate, _launch_token)


def _header(scope: dict, name: bytes) -> str | None:
    for key, value in scope.get("headers") or []:
        if key == name:
            return value.decode("latin-1")
    return None


def _query_token(scope: dict) -> str | None:
    raw = (scope.get("query_string") or b"").decode("latin-1")
    for part in raw.split("&"):
        name, _, value = part.partition("=")
        if name == TOKEN_QUERY:
            return value
    return None


def _peer_allowed(scope: dict) -> bool:
    """Linux : la connexion vient-elle de notre compte (ou de root) ? Ailleurs,
    ou si le noyau ne permet pas de le savoir, la garde s'efface."""
    client, server = scope.get("client"), scope.get("server")
    if not client or not server:
        return True
    try:
        verdict = loopback_owner.client_is_trusted((server[0], int(server[1])), (client[0], int(client[1])))
    except (TypeError, ValueError, IndexError):
        return True
    return verdict is not False


def _origin_allowed(origin: str) -> bool:
    """Les origines Vite (5173) ne valent qu'en dev, c'est-à-dire sans coque.

    En production le frontend est servi par ce serveur, donc même origine : un
    processus local qui écouterait sur 5173 n'a rien à faire ici. Il lui
    faudrait encore le nonce, mais on retire l'exception plutôt que de compter
    sur la garde suivante."""
    if origin in ALLOWED_ORIGINS:
        return True
    return _launch_token is None and origin in DEV_ORIGINS


class LocalOnlyGuard:
    """Middleware ASGI pur : couvre HTTP **et** WebSocket (les middlewares
    `@app.middleware("http")` de Starlette ignorent les scopes websocket, or
    les deux endpoints WS du lecteur/brainstorming doivent être gardés avant
    `ws.accept()`)."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        if not _peer_allowed(scope):
            await self._reject(scope, receive, send, "connection from another account")
            return

        host = _header(scope, b"host")
        if host not in ALLOWED_HOSTS:
            await self._reject(scope, receive, send, "forbidden host")
            return

        origin = _header(scope, b"origin")
        if origin is not None and not _origin_allowed(origin):
            await self._reject(scope, receive, send, "forbidden origin")
            return

        if self._guarded_api(scope) and _header(scope, b"sec-fetch-site") in FOREIGN_FETCH_SITES:
            await self._reject(scope, receive, send, "cross-site request")
            return

        if self._token_required(scope) and not self._token_ok(scope):
            await self._reject(scope, receive, send, "missing or invalid launch token")
            return

        await self.app(scope, receive, send)

    @staticmethod
    def _guarded_api(scope: dict) -> bool:
        path = scope.get("path") or ""
        return path.startswith("/api") and path not in TOKEN_EXEMPT_PATHS

    @classmethod
    def _token_required(cls, scope: dict) -> bool:
        if _launch_token is None:
            return False  # dev sans coque : pas de nonce configuré
        return cls._guarded_api(scope)

    @staticmethod
    def _token_ok(scope: dict) -> bool:
        # En-tête (`fetch` du frontend, coque) ou query (WebSocket, <img>,
        # téléchargements : impossible d'y joindre un en-tête). Plus de cookie
        # (B4) : les cookies ne sont pas isolés par port, toute page servie
        # par un autre programme de 127.0.0.1 pouvait le lire.
        return _token_matches(_header(scope, TOKEN_HEADER.encode())) or _token_matches(_query_token(scope))

    @staticmethod
    async def _reject(scope, receive, send, reason: str) -> None:
        if scope["type"] == "websocket":
            # Refus du handshake avant tout accept (uvicorn répond 403).
            await receive()
            await send({"type": "websocket.close", "code": 4403})
            return
        body = ('{"error": "%s"}' % reason).encode()
        await send({
            "type": "http.response.start",
            "status": 403,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        })
        await send({"type": "http.response.body", "body": body})


# ── S9 : en-têtes de sécurité — défense en profondeur de S6 ─────────────────
#
# S6 échappe tout texte injecté en HTML. La CSP est ce qui tient le jour où un
# nouvel appelant l'oublie : sans `'unsafe-inline'` dans `script-src`, un
# `<img onerror=…>` injecté (sortie de LLM, texte de document) ne s'exécute pas.
# Et dans ce webview, un script qui s'exécute parle au pont natif
# (`desktop/pywebview_main.py:_create_window`).
#
#   * `'unsafe-eval'` : pywebview fabrique ses fonctions d'API avec
#     `new Function(…)` (`webview/js/api.js`) — sans lui, `pick_pdf` disparaît.
#     Il n'ouvre rien à une injection HTML : il faut déjà exécuter du JS.
#   * `style-src 'unsafe-inline'` : KaTeX et les surlignages produisent des
#     attributs `style="…"`, et pywebview injecte des balises `<style>`.
#   * `connect-src` nomme le WebSocket : WebKit n'a pas toujours fait
#     correspondre `'self'` aux schémas `ws:`.
#   * Aucun script inline : l'amorce du thème vit dans `public/theme-boot.js`.
CONTENT_SECURITY_POLICY = "; ".join((
    "default-src 'self'",
    "script-src 'self' 'unsafe-eval'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    f"connect-src 'self' ws://{HOST}:{PORT} ws://localhost:{PORT}",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
))

SECURITY_HEADERS = (
    (b"content-security-policy", CONTENT_SECURITY_POLICY.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
)


class SecurityHeaders:
    """Middleware ASGI : pose `SECURITY_HEADERS` sur chaque réponse HTTP."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), *SECURITY_HEADERS]}
            await send(message)

        await self.app(scope, receive, send_with_headers)


# ── S2 : confinement de l'import PDF ────────────────────────────────────────

# Racines supplémentaires (tests, dossiers hors home) : chemins séparés par
# os.pathsep dans NWOL_IMPORT_ROOTS.
IMPORT_ROOTS_ENV = "NWOL_IMPORT_ROOTS"


def import_roots() -> list[Path]:
    roots = [Path.home()]
    extra = os.environ.get(IMPORT_ROOTS_ENV, "")
    for raw in extra.split(os.pathsep):
        raw = raw.strip()
        if raw:
            roots.append(Path(raw))
    return [Path(os.path.realpath(r)) for r in roots]


def import_path_allowed(path: str) -> bool:
    """Vrai si `path` est un vrai fichier importable (PDF ou code) confiné aux
    racines autorisées.

    Résout les liens symboliques (`realpath`) : un lien home -> /etc/x.pdf est
    rejeté car la cible résolue sort des racines.

    Un chemin réseau est rejeté AVANT toute résolution, sur son seul texte :
    sous Windows, résoudre `\\\\hôte\\partage\\…` contacte l'hôte (B3)."""
    if not path or is_network_path(path) or ".." in Path(path).parts:
        return False
    real = Path(os.path.realpath(path))
    if not real.is_file():
        return False
    # PDF ou fichier de code, d'après le nom (contenu validé plus loin) : la
    # règle de code_reader, celle de l'envoi et de la restauration.
    from services import code_reader

    if not code_reader.is_openable(str(real)):
        return False
    return any(real.is_relative_to(root) for root in import_roots())
