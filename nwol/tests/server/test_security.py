# Tests sécurité P0 : S1 (Host/Origin/nonce), S2 (confinement import), S3
# (handler d'erreur global) + invariant réseau (anti-0.0.0.0).
import os

import pytest


# ── Invariant réseau ─────────────────────────────────────────────────────────

def test_server_binds_loopback_only():
    from server.config import HOST

    assert HOST == "127.0.0.1"


# ── S1 : garde Host (anti DNS-rebinding) ────────────────────────────────────

def test_foreign_host_rejected(client):
    res = client.get("/api/health", headers={"host": "evil.example:8756"})
    assert res.status_code == 403


def test_loopback_hosts_accepted(client):
    assert client.get("/api/health", headers={"host": "127.0.0.1:8756"}).status_code == 200
    assert client.get("/api/health", headers={"host": "localhost:8756"}).status_code == 200


def test_foreign_host_rejected_on_websocket(client):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/reader/1/stream", headers={"host": "evil.example:8756"}):
            pass


# ── S1 : garde Origin (anti CSRF cross-site) ────────────────────────────────

def test_foreign_origin_rejected(client):
    res = client.get("/api/library/recent", headers={"origin": "https://evil.example"})
    assert res.status_code == 403


def test_dev_and_same_origins_accepted(client):
    assert client.get("/api/health", headers={"origin": "http://localhost:5173"}).status_code == 200
    assert client.get("/api/health", headers={"origin": "http://127.0.0.1:8756"}).status_code == 200


# ── S1 : nonce de lancement (coque desktop) ─────────────────────────────────

@pytest.fixture
def launch_token():
    from server import security

    security.set_launch_token("nonce-de-test")
    yield "nonce-de-test"
    security.set_launch_token(None)


def test_dev_origins_rejected_once_the_shell_runs(client, launch_token):
    """Avec la coque (nonce configuré), le frontend est servi par ce serveur :
    l'origine Vite n'a plus de raison d'être acceptée, même avec le bon nonce."""
    headers = {"x-launch-token": launch_token}
    assert client.get("/api/library/recent", headers={**headers, "origin": "http://localhost:5173"}).status_code == 403
    assert client.get("/api/library/recent", headers={**headers, "origin": "http://127.0.0.1:8756"}).status_code == 200


def test_security_headers_on_frontend_and_api(client):
    """S9 : CSP sans script inline — un `<img onerror>` injecté ne s'exécute pas."""
    response = client.get("/api/health")
    csp = response.headers["content-security-policy"]
    script_src = next(d for d in csp.split("; ") if d.startswith("script-src"))
    assert "'unsafe-inline'" not in script_src
    assert "frame-ancestors 'none'" in csp
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_api_schema_and_docs_not_served(client, launch_token, path):
    """La documentation interactive de FastAPI vit hors de `/api`, donc hors de
    la garde du nonce : elle publiait le schéma complet de l'API et chargeait
    Swagger UI / ReDoc depuis un CDN. Au mieux, la page de l'app répond."""
    body = client.get(path).text.lower()
    assert "swagger" not in body
    assert "redoc" not in body
    assert '"openapi"' not in body


def test_bundle_mime_types_do_not_depend_on_the_windows_registry():
    """Un registre Windows qui mappe `.js` sur `text/plain` ne doit pas atteindre
    le bundle : avec `nosniff`, le navigateur refuserait d'exécuter les scripts."""
    import mimetypes

    from server.app import create_app

    mimetypes.add_type("text/plain", ".js")  # ce que certains postes Windows déclarent
    mimetypes.add_type("text/xml", ".svg")
    create_app()

    assert mimetypes.guess_type("index-abc123.js")[0] == "text/javascript"
    assert mimetypes.guess_type("index-abc123.css")[0] == "text/css"
    assert mimetypes.guess_type("favicon.svg")[0] == "image/svg+xml"


def test_token_required_when_configured(client, launch_token):
    assert client.get("/api/library/recent").status_code == 403


def test_health_exempt_from_token(client, launch_token):
    # Sonde de démarrage de la coque : ne révèle aucune donnée.
    assert client.get("/api/health").status_code == 200


def test_token_accepted_via_header_and_query(client, launch_token):
    ok = client.get("/api/library/recent", headers={"x-launch-token": launch_token})
    assert ok.status_code == 200
    ok = client.get(f"/api/library/recent?lt={launch_token}")
    assert ok.status_code == 200


def test_a_cookie_no_longer_carries_the_token(client, launch_token):
    """B4 : les cookies ne sont pas isolés par port. Toute page servie par un
    autre programme de 127.0.0.1 lisait `nwol_lt` (et le recevait dans ses
    propres requêtes) ; un autre compte pouvait ainsi rejouer le nonce."""
    res = client.get("/api/library/recent", headers={"cookie": f"nwol_lt={launch_token}"})
    assert res.status_code == 403


def test_wrong_token_rejected(client, launch_token):
    res = client.get("/api/library/recent", headers={"x-launch-token": "faux-nonce"})
    assert res.status_code == 403


def test_websocket_requires_token(client, launch_token):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/reader/1/stream"):
            pass
    # Avec le nonce en query (comme le frontend) : le handshake passe.
    with client.websocket_connect(f"/api/reader/1/stream?lt={launch_token}"):
        pass


def test_static_frontend_not_token_gated(client, launch_token):
    # Hors /api : la coquille statique reste servie (le nonce protège les données).
    res = client.get("/")
    assert res.status_code in (200, 404)  # 404 si frontend/dist absent (CI)


# ── S1 : Fetch Metadata (mode navigateur) ───────────────────────────────────

@pytest.mark.parametrize("site", ["same-site", "cross-site"])
def test_requests_from_another_site_or_local_port_rejected(client, launch_token, site):
    """Mode navigateur : une page servie par un autre port de 127.0.0.1 est du
    même SITE — notre cookie de nonce part avec son `<img>`, qui n'a pas
    d'Origin. Le navigateur, lui, dit d'où vient la requête."""
    headers = {"x-launch-token": launch_token, "sec-fetch-site": site}
    assert client.get("/api/library/recent", headers=headers).status_code == 403
    assert client.get(f"/api/library/recent?lt={launch_token}", headers={"sec-fetch-site": site}).status_code == 403


@pytest.mark.parametrize("site", ["same-origin", "none"])
def test_own_page_and_user_navigation_accepted(client, launch_token, site):
    """`same-origin` : notre propre page ; `none` : adresse tapée, favori,
    `webbrowser.open` de la coque."""
    headers = {"x-launch-token": launch_token, "sec-fetch-site": site}
    assert client.get("/api/library/recent", headers=headers).status_code == 200


def test_fetch_metadata_rejected_on_websocket(client, launch_token):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            f"/api/reader/1/stream?lt={launch_token}", headers={"sec-fetch-site": "same-site"},
        ):
            pass


def test_fetch_metadata_also_guards_dev_mode(client):
    """Sans coque (dev, pas de nonce), l'API n'a que ses gardes d'en-têtes : une
    page d'un autre port local ne doit pas pouvoir y lire à l'aveugle non plus."""
    assert client.get("/api/library/recent", headers={"sec-fetch-site": "same-site"}).status_code == 403
    assert client.get("/api/library/recent", headers={"sec-fetch-site": "same-origin"}).status_code == 200
    assert client.get("/api/health", headers={"sec-fetch-site": "cross-site"}).status_code == 200


# ── B4 : preuve d'identité de l'instance ────────────────────────────────────

CHALLENGE = "0123456789abcdef" * 4


def test_the_instance_proves_its_token_without_receiving_it(client, launch_token):
    """Un second lancement interroge l'instance qui tient le port SANS lui
    présenter le nonce ; elle répond HMAC(nonce, défi)."""
    from server import security

    res = client.get(f"/api/health/instance?challenge={CHALLENGE}")
    assert res.status_code == 200
    assert res.json() == {"proof": security.compute_instance_proof(launch_token, CHALLENGE)}
    other = security.compute_instance_proof("autre-nonce", CHALLENGE)
    assert res.json()["proof"] != other


def test_the_proof_is_not_a_token(client, launch_token):
    proof = client.get(f"/api/health/instance?challenge={CHALLENGE}").json()["proof"]
    assert client.get("/api/library/recent", headers={"x-launch-token": proof}).status_code == 403


@pytest.mark.parametrize("challenge", ["", "court", "Z" * 64, "0" * 129, CHALLENGE + "&lt=x"])
def test_a_malformed_challenge_gets_no_proof(client, launch_token, challenge):
    from urllib.parse import quote

    res = client.get(f"/api/health/instance?challenge={quote(challenge)}")
    assert res.status_code == 200 and res.json() == {"proof": None}


def test_a_tokenless_dev_server_proves_nothing(client):
    assert client.get(f"/api/health/instance?challenge={CHALLENGE}").json() == {"proof": None}


def test_the_proof_route_stays_open_when_the_database_is_refused():
    """Une instance qui affiche « Mets à jour Meta-Capp » doit être rouverte."""
    from server import security
    from server.database_guard import OPEN_PATHS

    assert security.INSTANCE_PROOF_PATH in OPEN_PATHS
    assert security.INSTANCE_PROOF_PATH in security.TOKEN_EXEMPT_PATHS


# ── B4 : sous Linux, rien pour un autre compte de la machine ────────────────

@pytest.fixture
def connection_from(monkeypatch):
    """Simule la réponse de `utils/loopback_owner` pour chaque connexion."""
    from server import security

    verdict: dict = {"value": None}
    seen: list = []

    def client_is_trusted(server_end, client_end):
        seen.append((server_end, client_end))
        return verdict["value"]

    monkeypatch.setattr(security.loopback_owner, "client_is_trusted", client_is_trusted)
    return verdict, seen


def test_a_connection_from_another_account_is_refused(client, launch_token, connection_from):
    """Un jeton lu par un autre compte (ligne de commande du navigateur sous
    Linux) ne lui sert à rien : la connexion elle-même est refusée."""
    from starlette.websockets import WebSocketDisconnect

    verdict, _seen = connection_from
    verdict["value"] = False
    headers = {"x-launch-token": launch_token}
    assert client.get("/api/library/recent", headers=headers).status_code == 403
    assert client.get("/api/health").status_code == 403
    assert client.get("/").status_code == 403
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/api/reader/1/stream?lt={launch_token}"):
            pass


@pytest.mark.parametrize("value", [True, None])
def test_own_account_or_unknown_owner_passes_to_the_other_guards(client, launch_token, connection_from, value):
    verdict, seen = connection_from
    verdict["value"] = value
    assert client.get("/api/library/recent", headers={"x-launch-token": launch_token}).status_code == 200
    assert client.get("/api/library/recent").status_code == 403  # le nonce reste exigé
    assert seen, "la garde n'a pas consulté le propriétaire de la connexion"


# ── S2 : confinement de l'import PDF ────────────────────────────────────────

@pytest.fixture
def allowed_root(tmp_path, monkeypatch):
    root = tmp_path / "autorise"
    root.mkdir()
    monkeypatch.setenv("NWOL_IMPORT_ROOTS", str(root))
    # import_roots() inclut toujours Path.home(). Sur Windows le tmp_path de
    # pytest vit SOUS le profil utilisateur (C:\Users\...\AppData\Local\Temp),
    # donc un dossier « hors racine » y resterait autorisé par la racine home.
    # On confine home à un dossier dédié qui ne contient pas « ailleurs ».
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))          # POSIX
    monkeypatch.setenv("USERPROFILE", str(home))   # Windows
    monkeypatch.delenv("HOMEDRIVE", raising=False)
    monkeypatch.delenv("HOMEPATH", raising=False)
    return root


def test_import_rejects_nonexistent_and_non_pdf(client):
    assert client.post("/api/library/import", json={"path": "/nulle/part.pdf"}).status_code == 400
    assert client.post("/api/library/import", json={"path": "/etc/hosts"}).status_code == 400


def test_import_rejects_path_outside_allowed_roots(client, tmp_path, allowed_root):
    outside = tmp_path / "ailleurs"
    outside.mkdir()
    rogue = outside / "doc.pdf"
    rogue.write_bytes(b"%PDF-1.4 fake")
    res = client.post("/api/library/import", json={"path": str(rogue)})
    assert res.status_code == 400


def test_import_rejects_parent_traversal(client, allowed_root):
    sneaky = str(allowed_root / ".." / "ailleurs" / "doc.pdf")
    assert client.post("/api/library/import", json={"path": sneaky}).status_code == 400


def test_import_rejects_symlink_escaping_root(client, tmp_path, allowed_root):
    outside = tmp_path / "ailleurs"
    outside.mkdir()
    target = outside / "vrai.pdf"
    target.write_bytes(b"%PDF-1.4 fake")
    link = allowed_root / "lien.pdf"
    os.symlink(target, link)
    res = client.post("/api/library/import", json={"path": str(link)})
    assert res.status_code == 400


def test_import_accepts_pdf_in_allowed_root(client, monkeypatch, allowed_root):
    pdf = allowed_root / "cours.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")

    import services.orchestrator as orchestrator

    monkeypatch.setattr(orchestrator, "import_pdf", lambda path: {"id": 1, "path": path})
    res = client.post("/api/library/import", json={"path": str(pdf)})
    assert res.status_code == 200
    assert res.json()["id"] == 1


# ── S3 : handler d'erreur global ────────────────────────────────────────────

def test_unhandled_exception_returns_normalized_json(tmp_path, monkeypatch):
    import db

    db.close_connection()
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "nwol.db"))

    from fastapi.testclient import TestClient

    import server.routers.library as library_router
    from server.app import create_app

    def boom(limit=10):
        raise RuntimeError("boom interne")

    monkeypatch.setattr(library_router, "list_recent_documents", boom)
    with TestClient(
        create_app(), base_url="http://127.0.0.1:8756", raise_server_exceptions=False
    ) as tc:
        res = tc.get("/api/library/recent")
    db.close_connection()
    assert res.status_code == 500
    assert res.json() == {"error": "internal"}
    # La trace ne fuit jamais au client.
    assert "boom interne" not in res.text
