# db/__init__.py — Connexion SQLite par thread (threading.local)
import os
import sqlite3
import logging
import threading
from pathlib import Path
from config.settings import DB_PATH
from db.version import DatabaseTooNew, DatabaseUnavailable, probe_schema_version

__all__ = [
    "DatabaseTooNew",
    "DatabaseUnavailable",
    "close_connection",
    "get_connection",
    "refusal",
    "refuse",
]

logger = logging.getLogger("DB")
_local = threading.local()

# Garde de version (B1), par chemin de base : les tests changent `DB_PATH` d'un
# test à l'autre. Une base vérifiée ne l'est qu'une fois par processus ; une base
# refusée le reste jusqu'à la fin du processus, pour tous les fils.
_guard_lock = threading.Lock()
_verified: set[str] = set()
_refused: dict[str, DatabaseUnavailable] = {}


def get_connection() -> sqlite3.Connection:
    # Un refus vaut aussi pour les fils qui tiennent déjà une connexion : relu à
    # chaque appel (une lecture de dictionnaire), pas seulement à l'ouverture.
    reason = _refused.get(DB_PATH)
    if reason is not None:
        raise reason.fresh()
    conn: sqlite3.Connection | None = getattr(_local, "conn", None)
    if conn is None:
        # AVANT d'ouvrir en écriture : une base trop récente ne doit pas même
        # l'être (B1). C'est le seul chemin vers la base, fils de fond compris.
        _check_before_opening(DB_PATH)
        Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
        _create_private(DB_PATH)
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        # Sous le threadpool FastAPI, plusieurs threads peuvent écrire : on attend
        # jusqu'à 5 s qu'un verrou se libère plutôt que de lever SQLITE_BUSY
        # (« database is locked ») immédiatement.
        conn.execute("PRAGMA busy_timeout=5000")
        _harden_db_files()
        _local.conn = conn
        logger.info("Connexion SQLite ouverte (thread=%s) : %s", threading.current_thread().name, DB_PATH)
    return conn


def refusal() -> DatabaseUnavailable | None:
    """Pourquoi la base est refusée (B1, B2) ; None si elle sert normalement."""
    return _refused.get(DB_PATH)


def refuse(reason: DatabaseUnavailable) -> None:
    """Interdit la base pour le reste du processus, puis ferme la connexion de
    ce fil : plus rien ne l'ouvrira, ni ici ni ailleurs."""
    with _guard_lock:
        _refused[DB_PATH] = reason
        _verified.discard(DB_PATH)
    logger.error("Base de données laissée telle quelle : %s", reason)
    close_connection()


def _check_before_opening(path: str) -> None:
    """Lève l'exception de refus si la base `path` ne doit pas être ouverte."""
    reason = _refused.get(path)
    if reason is not None:
        raise reason.fresh()
    if path in _verified:
        return
    with _guard_lock:
        reason = _refused.get(path)
        if reason is None and path not in _verified:
            # Importé ici : `db.migrations` porte la version cible, et les tests
            # la font varier pour simuler une application plus ancienne.
            from db.migrations import TARGET_SCHEMA_VERSION

            found = probe_schema_version(path)
            if found is not None and found > TARGET_SCHEMA_VERSION:
                reason = DatabaseTooNew(found, TARGET_SCHEMA_VERSION)
                _refused[path] = reason
                logger.error("Base de données laissée telle quelle : %s", reason)
            else:
                _verified.add(path)
    if reason is not None:
        raise reason.fresh()


def _create_private(path: str) -> None:
    """Une base neuve naît vide en 0600, avant que SQLite l'ouvre : elle n'est
    jamais lisible par un autre compte, pas même un instant, et SQLite donne ce
    même mode à ses fichiers `-wal` et `-shm` (B3)."""
    if path == ":memory:" or path.startswith("file:"):
        return
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except FileExistsError:
        pass
    except OSError:
        pass  # sqlite3.connect dira mieux pourquoi


def _harden_db_files() -> None:
    """S7 : la DB contient le profil psychométrique et les Q&R de l'utilisateur
    -> lecture/écriture propriétaire uniquement (no-op silencieux sous Windows)."""
    for suffix in ("", "-wal", "-shm"):
        try:
            os.chmod(DB_PATH + suffix, 0o600)
        except OSError:
            pass


def close_connection() -> None:
    conn: sqlite3.Connection | None = getattr(_local, "conn", None)
    if conn:
        conn.close()
        _local.conn = None
        logger.info("Connexion SQLite fermée (thread=%s).", threading.current_thread().name)
    # La prochaine connexion relira la version : entre-temps, le fichier a pu
    # être remplacé (tests, restauration à la main).
    with _guard_lock:
        _verified.discard(DB_PATH)
