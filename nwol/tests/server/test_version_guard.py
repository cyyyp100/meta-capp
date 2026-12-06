# Garde de version (B1) : une base écrite par une version PLUS RÉCENTE de
# Meta-Capp n'est jamais modifiée par celle-ci. L'application démarre quand
# même, l'API se tait (503) et l'interface affiche « Mets à jour Meta-Capp ».
#
# Critère de fin de B1 : une base en version 48 ouverte par une application en
# version 47 ressort identique, octet pour octet. Ici, « 48 » est la version
# cible de l'application + 1.
from __future__ import annotations

import hashlib
import shutil
import sqlite3
import stat
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest

HOST = "127.0.0.1:8756"


def _target() -> int:
    from db import migrations

    return migrations.TARGET_SCHEMA_VERSION


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """Un dossier de données isolé, base `nwol.db` pas encore créée."""
    import db

    db.close_connection()
    folder = tmp_path / "data"
    folder.mkdir()
    monkeypatch.setattr(db, "DB_PATH", str(folder / "nwol.db"))
    yield folder
    db.close_connection()


def _make_newer_database() -> None:
    """La base telle que la laisserait une version plus récente : le schéma
    d'aujourd'hui, une version de plus, une table que cette version ne connaît
    pas, et une table d'aujourd'hui en moins — que `SCHEMA_SQL` recréerait s'il
    passait. Fermée proprement : ni `-wal` ni `-shm` à côté."""
    import db
    from db.schema import initialize_schema

    initialize_schema()
    conn = db.get_connection()
    with conn:
        conn.execute(
            "INSERT INTO documents (path, filename, page_count) VALUES ('/cours/algebre.pdf', 'algebre.pdf', 12)"
        )
        conn.execute("CREATE TABLE future_feature (id INTEGER PRIMARY KEY, payload TEXT)")
        conn.execute("DROP TABLE brainstorm_messages")
        conn.execute("UPDATE schema_version SET version = ?", (_target() + 1,))
    db.close_connection()


def _snapshot(folder: Path) -> dict[str, tuple]:
    """Chaque entrée du dossier ; pour un fichier : contenu, date et droits."""
    entries: dict[str, tuple] = {}
    for path in sorted(folder.rglob("*")):
        name = path.relative_to(folder).as_posix()
        if path.is_dir():
            entries[name] = ("dossier",)
        else:
            info = path.stat()
            entries[name] = (
                hashlib.sha256(path.read_bytes()).hexdigest(),
                info.st_mtime_ns,
                stat.S_IMODE(info.st_mode),
            )
    return entries


def _dump(db_path: Path) -> list[str]:
    """Le contenu LOGIQUE de la base, journal WAL compris. Le fichier seul ne
    suffit pas : tant qu'une connexion reste ouverte, une écriture dort dans
    `nwol.db-wal` et `nwol.db` ne bouge pas. À appeler APRÈS `_snapshot` : la
    lecture seule crée elle-même des fichiers `-wal` et `-shm`."""
    conn = sqlite3.connect(db_path.absolute().as_uri() + "?mode=ro", uri=True)
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


@contextmanager
def _running_app():
    """L'application complète, lifespan compris, comme la lance la coque."""
    from fastapi.testclient import TestClient

    from server.app import create_app

    with TestClient(create_app(), base_url=f"http://{HOST}") as client:
        client.headers["host"] = HOST
        yield client


def _assert_api_refuses(client) -> None:
    from starlette.websockets import WebSocketDisconnect

    for method, url, body in (
        ("GET", "/api/library/documents", None),
        ("GET", "/api/preferences", None),
        ("POST", "/api/preferences", {"tour_done": True}),
        ("GET", "/api/data/export", None),
        # La plus dangereuse : vider une base qu'on ne sait pas lire.
        ("POST", "/api/data/purge", {"confirm": "EFFACER"}),
    ):
        res = client.request(method, url, json=body)
        assert res.status_code == 503, url
        assert res.json()["code"] == "db_too_new", url
        assert res.headers["cache-control"] == "no-store"
    res = client.post("/api/data/import", content=b"SQLite format 3\x00")
    assert res.status_code == 503
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect("/api/reader/1/stream"):
            pass
    assert closed.value.code == 4503


def _copy_of(db_path: Path, dest: Path) -> Path:
    """Une copie de la base et de ses journaux, pour la lire sans toucher l'originale."""
    dest.mkdir()
    for side in ("", "-wal", "-shm"):
        source = Path(str(db_path) + side)
        if source.exists():
            shutil.copy2(source, dest / source.name)
    return dest / db_path.name


def test_a_newer_database_comes_out_byte_for_byte_identical(data_dir, tmp_path):
    import db
    from server.config import APP_VERSION
    from services.updates import RELEASES_PAGE

    _make_newer_database()
    assert [p.name for p in data_dir.iterdir()] == ["nwol.db"]
    before = _snapshot(data_dir)
    content_before = _dump(_copy_of(data_dir / "nwol.db", tmp_path / "avant"))

    with _running_app() as client:
        # La sonde de démarrage de la coque répond, et n'en dit pas plus.
        assert client.get("/api/health").json() == {"status": "ok", "version": APP_VERSION}
        assert client.get("/api/health/database").json() == {
            "state": "too_new",
            "found": _target() + 1,
            "supported": _target(),
            "download_url": RELEASES_PAGE,
        }
        _assert_api_refuses(client)
    db.close_connection()

    # Ni `-wal`, ni `-shm`, ni copie avant migration : rien n'a bougé…
    assert _snapshot(data_dir) == before
    # …et rien n'attend non plus dans un journal (SCHEMA_SQL aurait recréé
    # `brainstorm_messages`, le démarrage écrit dans une dizaine de tables).
    assert _dump(data_dir / "nwol.db") == content_before


def test_writes_left_in_the_wal_are_not_checkpointed(data_dir, tmp_path, monkeypatch):
    """Une version plus récente fermée brutalement : sa montée de version est
    encore dans `nwol.db-wal`. La lire est indispensable (le fichier principal
    dit encore l'ancienne version), la reverser dans la base serait l'écrire."""
    import db

    db_path = data_dir / "nwol.db"
    from db.schema import initialize_schema

    initialize_schema()
    db.close_connection()
    writer = sqlite3.connect(str(db_path))
    writer.execute("PRAGMA wal_autocheckpoint=0")
    with writer:
        writer.execute("UPDATE schema_version SET version = ?", (_target() + 1,))
    crashed = tmp_path / "crashed"
    crashed.mkdir()
    for name in ("nwol.db", "nwol.db-wal", "nwol.db-shm"):
        shutil.copy2(data_dir / name, crashed / name)
    writer.close()
    monkeypatch.setattr(db, "DB_PATH", str(crashed / "nwol.db"))
    main_before = (crashed / "nwol.db").read_bytes()
    wal_before = (crashed / "nwol.db-wal").read_bytes()
    content_before = _dump(_copy_of(crashed / "nwol.db", tmp_path / "avant"))

    with _running_app() as client:
        assert client.get("/api/health/database").json()["state"] == "too_new"
        _assert_api_refuses(client)
    db.close_connection()

    assert (crashed / "nwol.db").read_bytes() == main_before
    assert (crashed / "nwol.db-wal").read_bytes() == wal_before
    assert _dump(crashed / "nwol.db") == content_before
    assert sorted(p.name for p in crashed.iterdir()) == ["nwol.db", "nwol.db-shm", "nwol.db-wal"]


def test_the_refusal_holds_in_every_thread(data_dir):
    import db

    _make_newer_database()
    with pytest.raises(db.DatabaseTooNew):
        db.get_connection()
    errors: list[BaseException] = []

    def _open() -> None:
        try:
            db.get_connection()
        except BaseException as exc:  # noqa: BLE001 - on veut l'exception elle-même
            errors.append(exc)

    worker = threading.Thread(target=_open)
    worker.start()
    worker.join()
    assert len(errors) == 1 and isinstance(errors[0], db.DatabaseTooNew)
    assert db.refusal() is not None and db.refusal().found == _target() + 1


def test_the_schema_is_not_completed_when_the_read_only_check_fails(data_dir, monkeypatch):
    """Dossier sur un partage réseau, par exemple : la lecture seule échoue.
    `initialize_schema` relit la version dans la connexion normale, AVANT
    `SCHEMA_SQL` — qui recréerait la table disparue."""
    import db
    from db.schema import initialize_schema

    _make_newer_database()
    monkeypatch.setattr(db, "probe_schema_version", lambda _path: None)
    with pytest.raises(db.DatabaseTooNew):
        initialize_schema()
    with pytest.raises(db.DatabaseTooNew):
        db.get_connection()

    check = sqlite3.connect(f"file:{data_dir / 'nwol.db'}?mode=ro", uri=True)
    try:
        tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        version = check.execute("SELECT version FROM schema_version").fetchone()[0]
    finally:
        check.close()
    assert "brainstorm_messages" not in tables and "future_feature" in tables
    assert version == _target() + 1


def test_run_migrations_refuses_a_newer_database(data_dir):
    """Troisième ligne de défense, pour un appelant qui passerait à côté des deux autres."""
    import db
    from db.migrations import run_migrations
    from db.schema import initialize_schema

    initialize_schema()
    conn = db.get_connection()
    with conn:
        conn.execute("UPDATE schema_version SET version = ?", (_target() + 1,))
    with pytest.raises(db.DatabaseTooNew):
        run_migrations(conn)
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == _target() + 1


# ── Restauration d'une sauvegarde ────────────────────────────────────────────

def _candidate(tmp_path: Path, client, edit) -> bytes:
    """Une sauvegarde de la base actuelle, retouchée par `edit(conn)`."""
    path = tmp_path / "candidate.db"
    path.write_bytes(client.get("/api/data/export").content)
    conn = sqlite3.connect(str(path))
    with conn:
        edit(conn)
    conn.close()
    return path.read_bytes()


def _documents() -> list[str]:
    import db

    return [row["filename"] for row in db.get_connection().execute("SELECT filename FROM documents")]


def _safety_copies() -> list[Path]:
    import db

    current = Path(db.DB_PATH)
    return list(current.parent.glob(current.name + ".pre-import-*"))


def test_restore_refuses_a_backup_from_a_newer_version(client, tmp_path):
    import db

    newer = _candidate(
        tmp_path, client, lambda conn: conn.execute("UPDATE schema_version SET version = ?", (_target() + 1,))
    )
    with db.get_connection() as conn:
        conn.execute("INSERT INTO documents (path, filename, page_count) VALUES ('/x/garde.pdf', 'garde.pdf', 1)")

    res = client.post("/api/data/import", content=newer)
    assert res.status_code == 409
    assert res.json()["code"] == "backup_too_new"
    from i18n import t

    assert res.json()["detail"] == t("data.import_too_new")
    # La base en service n'a pas bougé, et aucune copie de sécurité n'a été prise.
    assert _documents() == ["garde.pdf"]
    assert _safety_copies() == []


@pytest.mark.parametrize(
    "edit",
    [
        # Une vue qui se fait passer pour la table des versions.
        lambda conn: conn.executescript(
            "DROP TABLE schema_version; CREATE VIEW schema_version AS SELECT 1 AS version;"
        ),
        # Une version qui n'est pas un entier.
        lambda conn: conn.executescript(
            "DROP TABLE schema_version; CREATE TABLE schema_version (version TEXT);"
            "INSERT INTO schema_version VALUES ('1');"
        ),
        # Une table sans colonne `version` : erreur SQLite, pas ValueError.
        lambda conn: conn.executescript(
            "DROP TABLE schema_version; CREATE TABLE schema_version (v INTEGER);"
            "INSERT INTO schema_version VALUES (1);"
        ),
    ],
    ids=["view", "text", "no-version-column"],
)
def test_restore_refuses_an_unreadable_version(client, tmp_path, edit):
    res = client.post("/api/data/import", content=_candidate(tmp_path, client, edit))
    assert res.status_code == 400
    assert _safety_copies() == []


def test_restore_still_accepts_a_backup_of_the_same_version(client):
    import db

    with db.get_connection() as conn:
        conn.execute("INSERT INTO documents (path, filename, page_count) VALUES ('/x/a.pdf', 'a.pdf', 1)")
    backup = client.get("/api/data/export").content
    with db.get_connection() as conn:
        conn.execute("DELETE FROM documents")
    assert client.post("/api/data/import", content=backup).status_code == 200
    assert _documents() == ["a.pdf"]
    assert client.get("/api/health/database").json() == {"state": "ok"}


# ── Après les relectures du 5 décembre (sécurité, invariants) ────────────────

@pytest.mark.parametrize(
    "script",
    [
        "DROP TABLE schema_version; CREATE VIEW schema_version AS SELECT 'x' AS version;",
        # Une erreur SQLite (« no such column »), et non une ValueError.
        "DROP TABLE schema_version; CREATE TABLE schema_version (v INTEGER); INSERT INTO schema_version VALUES (1);",
    ],
    ids=["view", "no-version-column"],
)
def test_an_unreadable_version_is_refused_without_writing(data_dir, tmp_path, script):
    """`schema_version` qui ne se lit plus (une vue, une table sans colonne
    `version`) : la base est refusée, l'écran général s'affiche, rien n'est
    écrit. Avant, le démarrage plantait et la coque n'ouvrait rien."""
    import db
    from db.schema import initialize_schema

    initialize_schema()
    with db.get_connection() as conn:
        conn.executescript(script)
    db.close_connection()
    content_before = _dump(_copy_of(data_dir / "nwol.db", tmp_path / "avant"))

    with _running_app() as client:
        assert client.get("/api/health/database").json() == {"state": "unavailable"}
        res = client.get("/api/library/documents")
        assert res.status_code == 503 and res.json()["code"] == "db_unavailable"
    db.close_connection()
    assert _dump(data_dir / "nwol.db") == content_before


def test_a_file_that_is_not_a_database_is_refused_untouched(data_dir):
    """Un mauvais fichier remis à la main à la place de nwol.db (la FAQ invite à
    manipuler ces fichiers) : l'écran général, et le fichier n'est pas touché.
    Avant, le démarrage plantait sans rien montrer."""
    db_path = data_dir / "nwol.db"
    db_path.write_bytes(b"ceci n'est pas une base SQLite, mais les notes de quelqu'un" * 100)
    before = _snapshot(data_dir)

    with _running_app() as client:
        assert client.get("/api/health/database").json() == {"state": "unavailable"}
        assert client.get("/api/library/documents").status_code == 503
    import db

    db.close_connection()
    assert _snapshot(data_dir) == before


def test_the_launch_token_is_still_checked_on_the_database_state(data_dir, monkeypatch):
    """Base refusée : `/api/health/database` répond toujours, mais derrière le
    nonce — c'est là qu'un second lancement vérifie celui de l'instance."""
    from server import security

    _make_newer_database()
    monkeypatch.setattr(security, "_launch_token", "nonce-de-test")
    with _running_app() as client:
        assert client.get("/api/health/database").status_code == 403
        res = client.get("/api/health/database", headers={security.TOKEN_HEADER: "nonce-de-test"})
        assert res.status_code == 200 and res.json()["state"] == "too_new"
        assert client.get("/api/health").status_code == 200  # sonde de démarrage, sans nonce


def test_a_refusal_reaches_threads_that_already_hold_a_connection(data_dir):
    """Un fil qui a déjà sa connexion (file LLM, WebSocket du lecteur) ne passe
    plus par l'ouverture : le refus doit l'arrêter quand même."""
    import db
    from db.schema import initialize_schema

    initialize_schema()
    opened, refused, done = threading.Event(), threading.Event(), threading.Event()
    outcome: list[BaseException | None] = []

    def _worker() -> None:
        db.get_connection()
        opened.set()
        refused.wait(5)
        try:
            db.get_connection()
            outcome.append(None)
        except BaseException as exc:  # noqa: BLE001 - on veut l'exception elle-même
            outcome.append(exc)
        finally:
            db.close_connection()
            done.set()

    worker = threading.Thread(target=_worker)
    worker.start()
    assert opened.wait(5)
    db.refuse(db.DatabaseTooNew(_target() + 1, _target()))
    refused.set()
    assert done.wait(5)
    worker.join()
    assert len(outcome) == 1 and isinstance(outcome[0], db.DatabaseTooNew)
