# db/backups.py — Une copie de la base avant chaque montée de version (B2).
#
# Une migration réécrit la base de l'élève, et ne sait pas revenir en arrière.
# Avant sa première écriture, `initialize_schema` prend donc une copie cohérente
# de la base, rangée dans `backups/` à côté d'elle :
#
#   backups/nwol-20261205-153012-v47.db    (date, heure, version qu'elle contient)
#
# Les `DB_BACKUP_KEEP` plus récentes sont gardées. Rien ne les restaure
# automatiquement : pas de bouton, donc moins de code et moins de surface
# d'attaque. Le README (« Revenir à une version précédente ») explique comment
# remettre une copie à la main.
#
# Chaque copie est un double complet des données de l'élève :
#   * dossier créé en 0700, fichier créé VIDE en 0600 avant que SQLite y écrive
#     (`VACUUM INTO` accepte un fichier vide) : jamais lisible par un autre
#     compte, pas même un instant ;
#   * écrite sous un nom temporaire, synchronisée sur le disque, puis renommée :
#     une copie coupée en route ne passe jamais pour bonne ;
#   * effacée par « Tout effacer » (services/data_export.purge_all_data).
#
# Ce module n'efface QUE ses propres fichiers, reconnus à leur nom exact, et ne
# supprime le dossier que vide : son emplacement dérive de `DB_PATH`, que
# `NWOL_DB_PATH` déplace en dev (même piège que services/uploads.py).
from __future__ import annotations

import logging
import os
import re
import sqlite3
import time
from pathlib import Path

import db
from config.settings import DB_BACKUP_KEEP
from db.version import DatabaseUnavailable

logger = logging.getLogger("DB.backups")

BACKUP_DIRNAME = "backups"
# Suffixe d'une copie en cours d'écriture (aussi celui de `services/data_export`).
PARTIAL_SUFFIX = ".partial"


class DatabaseBackupFailed(DatabaseUnavailable):
    """La copie d'avant migration a échoué (disque plein…) : la base n'est ni
    migrée ni touchée, et l'interface dit pourquoi."""

    state = "backup_failed"
    message_key = "db.backup_failed"


def backups_dir() -> Path:
    return Path(db.DB_PATH).parent / BACKUP_DIRNAME


def list_backups() -> list[Path]:
    """Les copies complètes de la base, de la plus ancienne à la plus récente."""
    folder = backups_dir()
    if not folder.is_dir():
        return []
    pattern = _name_pattern()
    found: list[tuple[tuple[str, int], Path]] = []
    for path in folder.iterdir():
        match = pattern.fullmatch(path.name)
        if match and path.is_file():
            found.append(((match.group(1), int(match.group(2) or 1)), path))
    return [path for _order, path in sorted(found)]


def backup_before_migration(conn: sqlite3.Connection, version: int) -> Path:
    """Copie cohérente de la base, encore en version `version`, avant qu'on la
    migre. Lève DatabaseBackupFailed si la copie n'a pas pu être faite : la
    base n'a alors pas été touchée, et ne doit pas l'être."""
    folder = backups_dir()
    try:
        folder.mkdir(mode=0o700, exist_ok=True)
        _make_private(folder)
        _discard(folder, partial_only=True)
        final = _new_path(folder, version)
        write_private_copy(conn, final)
    except (OSError, sqlite3.Error) as exc:
        logger.error("Copie de la base avant migration impossible : %s", exc)
        raise DatabaseBackupFailed(str(exc)) from exc
    logger.info("Base copiée avant migration (v%s) : %s/%s", version, BACKUP_DIRNAME, final.name)
    _rotate()
    return final


def write_private_copy(conn: sqlite3.Connection, final: Path) -> None:
    """Copie cohérente de la base de `conn` dans `final`. Partagée par les
    copies d'avant migration et par celle d'avant une restauration
    (services/data_export) : un seul soin, pas deux qui divergent.

    Fichier créé VIDE en 0600 avant que SQLite y écrive (jamais lisible par un
    autre compte, pas même un instant), sous un nom provisoire, synchronisé,
    renommé, et le renommage synchronisé lui aussi. Lève OSError ou
    sqlite3.Error ; la copie provisoire est alors effacée."""
    partial = final.with_name(final.name + PARTIAL_SUFFIX)
    try:
        os.close(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        if conn.in_transaction:
            conn.commit()  # VACUUM est impossible dans une transaction
        conn.execute("VACUUM INTO ?", (str(partial),))
        # VACUUM INTO ne synchronise pas sa sortie : une coupure de courant
        # juste après ne doit pas emporter la copie avec elle.
        with open(partial, "rb+") as copy:
            os.fsync(copy.fileno())
        os.replace(partial, final)
    except BaseException:
        try:
            partial.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    _sync_folder(final.parent)


def discard_all() -> None:
    """« Tout effacer » : chaque copie de la base, puis le dossier s'il est vide."""
    folder = backups_dir()
    if not folder.is_dir():
        return
    _discard(folder, partial_only=False)
    try:
        folder.rmdir()
    except OSError:
        pass  # pas vide (un fichier qui n'est pas à nous) ou verrouillé


def _name_pattern() -> re.Pattern[str]:
    """Le nom exact d'une copie de CETTE base : `<nom>-<date>-<heure>[-n]-v<version>.db`."""
    stem = re.escape(Path(db.DB_PATH).stem)
    return re.compile(rf"{stem}-(\d{{8}}-\d{{6}})(?:-(\d+))?-v(\d+)\.db")


def _new_path(folder: Path, version: int) -> Path:
    """Un nom libre ; deux copies dans la même seconde reçoivent un rang."""
    stem = Path(db.DB_PATH).stem
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for rank in range(1, 100):
        suffix = "" if rank == 1 else f"-{rank}"
        path = folder / f"{stem}-{stamp}{suffix}-v{version}.db"
        if not path.exists() and not path.with_name(path.name + PARTIAL_SUFFIX).exists():
            return path
    raise OSError("trop de copies de la base dans la même seconde")


def _rotate() -> None:
    """Garde les `DB_BACKUP_KEEP` copies les plus récentes, efface les autres."""
    copies = list_backups()
    for old in copies[: max(0, len(copies) - DB_BACKUP_KEEP)]:
        try:
            old.unlink()
            logger.info("Ancienne copie de la base effacée : %s", old.name)
        except OSError:  # pragma: no cover - fichier verrouillé (Windows)
            logger.warning("Ancienne copie de la base non effacée : %s", old.name)


def _discard(folder: Path, *, partial_only: bool) -> None:
    """Efface les copies inachevées (un arrêt brutal pendant la copie), et
    aussi les copies complètes si `partial_only` est faux."""
    pattern = _name_pattern()
    for path in folder.iterdir():
        name = path.name
        partial = name.endswith(PARTIAL_SUFFIX) and pattern.fullmatch(name[: -len(PARTIAL_SUFFIX)]) is not None
        complete = pattern.fullmatch(name) is not None
        if not path.is_file() or not (partial or (complete and not partial_only)):
            continue
        try:
            path.unlink()
        except OSError:  # pragma: no cover - fichier verrouillé (Windows)
            logger.warning("Copie de la base non effacée : %s", name)


def _make_private(folder: Path) -> None:
    """`mkdir(mode=…)` ne change pas un dossier qui existe déjà : un `backups/`
    créé avant, ou par un autre programme, est resserré ici (B3)."""
    if os.name == "nt":
        return
    try:
        os.chmod(folder, 0o700)
    except OSError:
        pass


def _sync_folder(folder: Path) -> None:
    """Le renommage doit lui aussi survivre à une coupure (POSIX ; sous Windows,
    un dossier ne s'ouvre pas ainsi)."""
    if os.name == "nt":
        return
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)
