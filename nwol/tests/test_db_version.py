# Lecture de la version d'une base sans rien écrire (db/version.py, B1).
from __future__ import annotations

import hashlib
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

from db.version import probe_schema_version, read_schema_version


def _wal_database(path: Path, version: int | None = 47) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode=WAL")
    with conn:
        conn.execute("CREATE TABLE schema_version (version INTEGER PRIMARY KEY)")
        if version is not None:
            conn.execute("INSERT INTO schema_version VALUES (?)", (version,))
    conn.close()


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_probe_reads_a_closed_database_and_leaves_no_file_behind(tmp_path):
    db_path = tmp_path / "nwol.db"
    _wal_database(db_path, 48)
    before = _digest(db_path)
    assert probe_schema_version(str(db_path)) == 48
    # `immutable` : ni `-wal` ni `-shm` créés, fichier identique.
    assert [p.name for p in tmp_path.iterdir()] == ["nwol.db"]
    assert _digest(db_path) == before


def test_probe_reads_the_writes_still_in_the_wal(tmp_path):
    """Le fichier principal dit 47, le journal 48 : c'est 48 qu'il faut voir."""
    live = tmp_path / "live"
    live.mkdir()
    _wal_database(live / "nwol.db", 47)
    writer = sqlite3.connect(str(live / "nwol.db"))
    writer.execute("PRAGMA wal_autocheckpoint=0")
    with writer:
        writer.execute("UPDATE schema_version SET version = 48")
    crashed = tmp_path / "crashed"
    crashed.mkdir()
    for name in ("nwol.db", "nwol.db-wal", "nwol.db-shm"):
        shutil.copy2(live / name, crashed / name)
    writer.close()

    main, wal = _digest(crashed / "nwol.db"), _digest(crashed / "nwol.db-wal")
    assert probe_schema_version(str(crashed / "nwol.db")) == 48
    assert _digest(crashed / "nwol.db") == main and _digest(crashed / "nwol.db-wal") == wal


def test_probe_handles_awkward_paths(tmp_path):
    # `?`, `#` et `%` ont un sens dans une URI : ils doivent rester des caractères.
    # Windows interdit `?` dans un nom de fichier : aucun chemin réel ne peut l'y
    # contenir, `#` et `%` suffisent à y éprouver l'échappement.
    question = "" if sys.platform == "win32" else "?"
    folder = tmp_path / f"Créations #2 {question}%20 50%"
    folder.mkdir()
    _wal_database(folder / "nwol.db", 12)
    assert probe_schema_version(str(folder / "nwol.db")) == 12


def test_probe_gives_up_quietly(tmp_path):
    assert probe_schema_version(str(tmp_path / "absente.db")) is None
    assert probe_schema_version(":memory:") is None
    assert probe_schema_version("") is None
    not_a_db = tmp_path / "texte.db"
    not_a_db.write_text("pas une base", encoding="utf-8")
    assert probe_schema_version(str(not_a_db)) is None
    without_rows = tmp_path / "neuve.db"
    _wal_database(without_rows, None)
    assert probe_schema_version(str(without_rows)) is None


def test_read_schema_version_on_a_database_without_versions():
    conn = sqlite3.connect(":memory:")
    assert read_schema_version(conn) is None
    conn.execute("CREATE TABLE schema_version (version INTEGER PRIMARY KEY)")
    assert read_schema_version(conn) is None
    conn.execute("INSERT INTO schema_version VALUES (47)")
    assert read_schema_version(conn) == 47


@pytest.mark.parametrize(
    "script",
    [
        "CREATE VIEW schema_version AS SELECT 1 AS version",
        "CREATE TABLE schema_version (version TEXT); INSERT INTO schema_version VALUES ('47')",
        "CREATE TABLE schema_version (version REAL); INSERT INTO schema_version VALUES (47.0)",
        "CREATE TABLE schema_version (version INTEGER); INSERT INTO schema_version VALUES (-3)",
        "CREATE TABLE schema_version (version INTEGER); INSERT INTO schema_version VALUES (9999999)",
        # SQLite lit les noms de table sans tenir compte de la casse.
        "CREATE VIEW SCHEMA_VERSION AS SELECT 1 AS version",
    ],
    ids=["view", "text", "real", "negative", "huge", "view-uppercase"],
)
def test_read_schema_version_rejects_what_is_not_a_version(script):
    conn = sqlite3.connect(":memory:")
    conn.executescript(script)
    with pytest.raises(ValueError):
        read_schema_version(conn)
