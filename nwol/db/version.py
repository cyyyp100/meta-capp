# db/version.py — Lire la version de schéma d'une base sans rien y écrire.
#
# Garde de version (B1) : une base écrite par une version PLUS RÉCENTE de
# Meta-Capp n'est jamais modifiée par une plus ancienne. Ni migrée, ni
# « complétée » par les `CREATE … IF NOT EXISTS` de `db/schema.py`, ni touchée par
# les étapes de démarrage qui suivent. Le numéro se lit donc AVANT toute
# connexion en écriture (`probe_schema_version`), et ce module ne sait que lire.
#
# Ce qu'il faut savoir de SQLite (vérifié avec 3.53) :
#   * `mode=ro` sur une base en WAL crée des fichiers `-wal` et `-shm` vides s'il
#     n'y en a pas, et les laisse derrière lui ;
#   * `immutable=1` n'en crée aucun, mais ignore le journal : il ne convient que
#     s'il n'y a ni `-wal` ni `-journal` à côté de la base ;
#   * dans les deux cas, le fichier principal ressort identique, octet pour octet.
from __future__ import annotations

import logging
import os
import sqlite3
from pathlib import Path

logger = logging.getLogger("DB.version")

# Une version plausible. Une sauvegarde à restaurer peut venir de n'importe où :
# un numéro négatif, géant ou d'un autre type que l'entier la rend invalide.
_MAX_PLAUSIBLE_VERSION = 100_000


class DatabaseUnavailable(RuntimeError):
    """La base ne doit pas être ouverte : l'application démarre quand même, sans
    y toucher, et l'interface dit pourquoi (`state`)."""

    state = "unavailable"
    message_key = "db.unavailable"

    @property
    def code(self) -> str:
        return f"db_{self.state}"

    def describe(self) -> dict:
        return {"state": self.state}

    def fresh(self) -> DatabaseUnavailable:
        """Une nouvelle instance, sans trace : la même raison est relevée par
        plusieurs fils, et une exception partagée accumulerait leurs piles."""
        return type(self)(*self.args)


class DatabaseTooNew(DatabaseUnavailable):
    """La base vient d'une version de Meta-Capp plus récente que celle-ci (B1)."""

    state = "too_new"
    message_key = "db.too_new"

    def __init__(self, found: int, supported: int) -> None:
        super().__init__(found, supported)
        self.found = found
        self.supported = supported

    def __str__(self) -> str:
        return f"base en version {self.found}, cette application lit jusqu'à la version {self.supported}"

    def describe(self) -> dict:
        return {"state": self.state, "found": self.found, "supported": self.supported}


def read_schema_version(conn: sqlite3.Connection) -> int | None:
    """La version enregistrée dans `schema_version`, ou None si la base n'en a
    pas (neuve, ou antérieure au versionnage du schéma).

    Lève ValueError si `schema_version` existe sans être une vraie table (une
    vue, par exemple), ou si la version n'est pas un entier plausible."""
    # NOCASE : SQLite résout les noms de table sans tenir compte de la casse. Une
    # table `SCHEMA_VERSION` est celle que lira `_current_version`.
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = 'schema_version' COLLATE NOCASE"
    ).fetchone()
    if row is None:
        return None
    if row[0] != "table":
        raise ValueError("schema_version n'est pas une table")
    row = conn.execute("SELECT version FROM schema_version ORDER BY version DESC LIMIT 1").fetchone()
    if row is None:
        return None
    version = row[0]
    # `type(…) is int` : un booléen n'existe pas en SQLite, mais un texte « 48 »
    # ou un réel 48.0, si — et ni l'un ni l'autre n'est une version.
    if type(version) is not int or not 0 < version <= _MAX_PLAUSIBLE_VERSION:
        raise ValueError(f"version de schéma invalide : {version!r}")
    return version


def probe_schema_version(path: str) -> int | None:
    """La version de la base `path`, lue sans rien écrire sur le disque.

    None si le fichier n'existe pas (première ouverture) ou s'il ne se lit pas
    ainsi : la vérification se refait alors dans la connexion normale, avant
    toute écriture (`db/schema.initialize_schema`)."""
    if not path or path == ":memory:" or not os.path.isfile(path):
        return None
    # Un journal à côté de la base : des écritures y attendent peut-être, que
    # seule une lecture par `mode=ro` voit. Sinon `immutable`, qui ne crée rien.
    has_journal = any(os.path.exists(path + suffix) for suffix in ("-wal", "-journal"))
    query = "?mode=ro" if has_journal else "?mode=ro&immutable=1"
    try:
        uri = Path(path).absolute().as_uri() + query
        conn = sqlite3.connect(uri, uri=True)
    except (ValueError, sqlite3.Error):
        # Chemin réseau (UNC) sous Windows, fichier illisible : la vérification
        # de secours, dans la connexion normale, prend le relais.
        logger.warning("Version de la base illisible en lecture seule : %s", path, exc_info=True)
        return None
    try:
        return read_schema_version(conn)
    except (sqlite3.Error, ValueError):
        logger.warning("Version de la base illisible en lecture seule : %s", path, exc_info=True)
        return None
    finally:
        conn.close()
