# Copie de la base avant chaque montée de version (db/backups.py, B2).
#
# Critère de fin de B2 : c'est testé, retour en arrière compris. Le retour en
# arrière suit pas à pas la FAQ du README (« Revenir à une version précédente ») :
# quitter, mettre de côté nwol.db et ses journaux, copier la sauvegarde sous le
# nom nwol.db, relancer l'ancienne version.
from __future__ import annotations

import os
import shutil
import sqlite3
import stat
from pathlib import Path

import pytest

POSIX = os.name != "nt"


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


def _as_app_version(monkeypatch, version: int) -> None:
    """L'application « en version `version` » : sa version cible de schéma."""
    from db import migrations

    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", version)


def _target() -> int:
    from config.settings import DB_SCHEMA_VERSION

    return DB_SCHEMA_VERSION


def _old_database_with_a_card(monkeypatch) -> int:
    """Une base laissée par la version précédente, avec une carte de l'élève.
    La connexion reste ouverte : la carte est encore dans le journal WAL, et la
    copie doit la contenir quand même."""
    from db.flashcards import save_flashcard
    from db.schema import initialize_schema

    _as_app_version(monkeypatch, _target() - 1)
    initialize_schema()
    return save_flashcard(1, None, "Que vaut P(B) ?", "La probabilité totale.", source="manual")


def _read(path: Path, sql: str) -> list[tuple]:
    conn = sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _tables(path: Path) -> set[str]:
    return {name for (name,) in _read(path, "SELECT name FROM sqlite_master WHERE type='table'")}


def _schema(path: Path) -> set[tuple]:
    """Tout le schéma (tables, colonnes, index) : une migration peut ajouter une
    table comme une colonne."""
    return set(_read(path, "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL"))


def test_a_migration_is_preceded_by_a_copy_of_the_old_database(data_dir, monkeypatch):
    import db
    from db.backups import list_backups
    from db.schema import initialize_schema

    _old_database_with_a_card(monkeypatch)
    assert list_backups() == []  # base neuve : rien à copier
    tables_before = _tables(data_dir / "nwol.db")
    schema_before = _schema(data_dir / "nwol.db")

    _as_app_version(monkeypatch, _target())
    initialize_schema()

    [copy] = list_backups()
    assert copy.parent == data_dir / "backups"
    assert copy.name.startswith("nwol-") and copy.name.endswith(f"-v{_target() - 1}.db")
    # La copie est la base d'AVANT : son ancienne version, ses tables d'alors
    # (pas celles que la migration ajoute), et la carte qui n'était encore que
    # dans le journal WAL.
    assert _read(copy, "SELECT version FROM schema_version") == [(_target() - 1,)]
    assert _tables(copy) == tables_before and _schema(copy) == schema_before
    assert _schema(data_dir / "nwol.db") != schema_before
    assert _read(copy, "SELECT front FROM flashcards") == [("Que vaut P(B) ?",)]
    # La base, elle, est migrée.
    assert db.get_connection().execute("SELECT version FROM schema_version").fetchone()[0] == _target()
    if POSIX:
        assert stat.S_IMODE(copy.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(copy.stat().st_mode) == 0o600
    assert [p.name for p in copy.parent.iterdir()] == [copy.name]  # aucun fichier temporaire


def test_no_copy_for_a_new_or_an_up_to_date_database(data_dir):
    from db.schema import initialize_schema

    initialize_schema()  # base neuve
    initialize_schema()  # base à jour
    assert not (data_dir / "backups").exists()


def test_going_back_to_the_previous_version_with_the_copy(data_dir, monkeypatch):
    """Le retour en arrière de la FAQ, fait à la lettre."""
    import db
    from db.backups import list_backups
    from db.flashcards import get_flashcard
    from db.schema import initialize_schema

    card = _old_database_with_a_card(monkeypatch)
    _as_app_version(monkeypatch, _target())
    initialize_schema()  # la mise à jour : copie, puis migration
    [copy] = list_backups()

    # 1. Quitter Meta-Capp.
    db.close_connection()
    # 2. Mettre de côté nwol.db, et ses journaux s'ils sont là.
    aside = data_dir.parent / "mes-donnees-recentes"
    aside.mkdir()
    for name in ("nwol.db", "nwol.db-wal", "nwol.db-shm"):
        if (data_dir / name).exists():
            shutil.move(str(data_dir / name), str(aside / name))
    # 3. Copier la sauvegarde dans le dossier de données, sous le nom nwol.db.
    shutil.copy2(copy, data_dir / "nwol.db")
    # 4. Lancer l'ancienne version.
    _as_app_version(monkeypatch, _target() - 1)
    initialize_schema()

    assert db.refusal() is None
    assert get_flashcard(card)["front"] == "Que vaut P(B) ?"
    assert db.get_connection().execute("SELECT version FROM schema_version").fetchone()[0] == _target() - 1
    assert list_backups() == [copy]  # aucune migration, donc aucune nouvelle copie

    # Les données mises de côté, plus récentes : cette version les refuse (B1)…
    db.close_connection()
    monkeypatch.setattr(db, "DB_PATH", str(aside / "nwol.db"))
    with pytest.raises(db.DatabaseTooNew):
        db.get_connection()
    # …et la dernière version les retrouve, intactes. Sur une copie : dans ce
    # processus, la garde reste fermée sur le chemin refusé.
    shutil.copy2(aside / "nwol.db", aside / "recent.db")
    monkeypatch.setattr(db, "DB_PATH", str(aside / "recent.db"))
    _as_app_version(monkeypatch, _target())
    initialize_schema()
    assert get_flashcard(card)["front"] == "Que vaut P(B) ?"


def test_only_the_most_recent_copies_are_kept(data_dir, monkeypatch):
    from config.settings import DB_BACKUP_KEEP
    from db.backups import list_backups
    from db.schema import initialize_schema

    _old_database_with_a_card(monkeypatch)
    folder = data_dir / "backups"
    folder.mkdir()
    olds = [folder / f"nwol-2025010{i}-120000-v{30 + i}.db" for i in range(1, 5)]
    for old in olds:
        old.write_bytes(b"ancienne copie")
    # Ce qui n'est pas une copie de CETTE base n'est jamais touché.
    foreign = [folder / "notes.txt", folder / "e2e-20250101-120000-v3.db", folder / "nwol-copie-perso.db"]
    for path in foreign:
        path.write_bytes(b"pas a nous")

    _as_app_version(monkeypatch, _target())
    initialize_schema()

    kept = list_backups()
    assert len(kept) == DB_BACKUP_KEEP == 3
    assert kept[:2] == olds[-2:]
    assert kept[-1].name.endswith(f"-v{_target() - 1}.db")
    assert all(path.exists() for path in foreign)


def test_a_failed_copy_stops_the_migration(data_dir, monkeypatch):
    """Disque plein : pas de copie, donc pas de migration. La base reste dans
    son ancienne version, intacte, et l'application dit pourquoi."""
    import db
    import db.backups
    from db.backups import DatabaseBackupFailed
    from db.schema import initialize_schema

    _old_database_with_a_card(monkeypatch)
    db.close_connection()
    db_path = data_dir / "nwol.db"
    tables_before = _tables(db_path)
    schema_before = _schema(db_path)
    real_execute = sqlite3.Connection.execute

    def _disk_full(conn, sql, *args):
        if sql.startswith("VACUUM INTO"):
            raise sqlite3.OperationalError("database or disk is full")
        return real_execute(conn, sql, *args)

    class _FullDiskConnection(sqlite3.Connection):
        execute = _disk_full

    real_connect = sqlite3.connect
    monkeypatch.setattr(db.sqlite3, "connect", lambda *a, **k: real_connect(*a, factory=_FullDiskConnection, **k))
    _as_app_version(monkeypatch, _target())

    with pytest.raises(DatabaseBackupFailed):
        initialize_schema()
    assert isinstance(db.refusal(), DatabaseBackupFailed)
    with pytest.raises(DatabaseBackupFailed):
        db.get_connection()
    monkeypatch.setattr(db.sqlite3, "connect", real_connect)

    assert _read(db_path, "SELECT version FROM schema_version") == [(_target() - 1,)]
    assert _tables(db_path) == tables_before and _schema(db_path) == schema_before
    assert list((data_dir / "backups").iterdir()) == []  # ni copie, ni fichier temporaire

    from fastapi.testclient import TestClient

    from server.app import create_app

    with TestClient(create_app(), base_url="http://127.0.0.1:8756") as client:
        client.headers["host"] = "127.0.0.1:8756"
        assert client.get("/api/health/database").json() == {"state": "backup_failed"}
        res = client.get("/api/library/documents")
        assert res.status_code == 503 and res.json()["code"] == "db_backup_failed"


def test_a_copy_cut_short_is_cleaned_up(data_dir, monkeypatch):
    """Un arrêt brutal pendant la copie laisse un `.partial` : il est effacé à
    la copie suivante, et ne compte jamais comme une copie."""
    from db.backups import list_backups
    from db.schema import initialize_schema

    _old_database_with_a_card(monkeypatch)
    folder = data_dir / "backups"
    folder.mkdir()
    leftover = folder / "nwol-20250101-120000-v40.db.partial"
    leftover.write_bytes(b"copie coupee")
    assert list_backups() == []

    _as_app_version(monkeypatch, _target())
    initialize_schema()
    assert not leftover.exists()
    assert len(list_backups()) == 1
