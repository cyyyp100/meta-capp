# services/data_export.py — Sauvegarde, restauration et effacement des données
# de l'élève (priorité 4.3 du plan : export/import de nwol.db + export des
# logs, base de la portabilité P2). UI-agnostique, comme le reste de services/.
#
# Une sauvegarde à restaurer peut venir de n'importe qui (B3) : l'élève choisit
# le fichier, mais son contenu est celui d'un autre. Elle n'apporte donc que des
# DONNÉES. Son schéma, ses triggers, ses vues et ses tables inconnues n'entrent
# jamais dans la base en service :
#
#   1. elle est écrite dans un dossier temporaire privé ;
#   2. refusée si elle contient une table virtuelle (avant toute autre lecture),
#      si SQLite y trouve des erreurs, si elle n'a pas de table `documents`, ou
#      si sa version est illisible ou plus récente que l'application (B1) ;
#   3. ses triggers et ses vues sont supprimés (l'application n'en définit
#      aucun), puis elle est migrée par les étapes du démarrage ;
#   4. les chemins de ses documents sont vérifiés (`_check_document_paths`) ;
#   5. une base neuve est construite par le code de l'application, et les
#      données des tables de l'application y sont recopiées, colonne par colonne ;
#   6. la base en service est copiée (`nwol.db.pre-import-…`), puis remplacée
#      par l'API backup : les connexions des autres fils restent valides. Si la
#      mise en service échoue ensuite, la copie revient d'elle-même.
#
# Un refus avant l'étape 6 laisse la base en service telle quelle.
#
# « Tout effacer » remplace la base de la même façon, par une base neuve et
# vide : rien de l'ancienne ne survit, pas même un trigger planté par une
# sauvegarde restaurée avant ces gardes.
from __future__ import annotations

import glob
import logging
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

import db
from config.settings import ASSETS_DIR, LOG_FILE
from db import backups, migrations
from db.schema import complete_schema, initialize_schema, upgrade_schema
from db.version import read_schema_version
from i18n import t
from utils.paths import is_local_absolute, is_network_path

logger = logging.getLogger("services.data_export")

SQLITE_MAGIC = b"SQLite format 3\x00"
MAX_IMPORT_BYTES = 512 * 1024 * 1024  # garde-fou grossier (DB locale ~Mo)
# Copie de la base prise juste avant une restauration : `nwol.db.pre-import-…`.
SAFETY_BACKUP_MARK = ".pre-import-"
_PARTIAL = ".partial"
# Au-delà, un identifiant ne vient pas de l'application : SQLite refuserait
# ensuite toute nouvelle ligne dans sa table (AUTOINCREMENT épuisé).
_MAX_PLAUSIBLE_ID = 2**53
# Les domaines de génération (llm/ollama_client) : une tâche en attente porte
# sur des documents de la base remplacée.
_LLM_DOMAINS = ("default", "lang", "background")


class RestoreRefused(ValueError):
    """Une sauvegarde refusée. `code` part au client et `message_key` est la clé
    du message : jamais le texte d'une exception (CodeQL py/stack-trace-exposure).

    La base en service n'a pas changé, sauf pour `backup_not_recovered` : elle
    a été remplacée, et la copie de sécurité n'a pas pu être remise."""

    def __init__(self, code: str, message_key: str) -> None:
        super().__init__(t(message_key))
        self.code = code
        self.message_key = message_key


class BackupTooNew(RestoreRefused):
    """La sauvegarde vient d'une version de Meta-Capp plus récente que celle-ci
    (B1) : la restaurer, ce serait installer une base que cette version ne sait
    pas lire, et qu'elle ne doit pas modifier."""

    def __init__(self) -> None:
        super().__init__("backup_too_new", "data.import_too_new")


def _unusable() -> RestoreRefused:
    return RestoreRefused("backup_unusable", "data.import_unusable")


def _unsafe_path() -> RestoreRefused:
    return RestoreRefused("backup_unsafe_path", "data.import_unsafe_path")


def export_db() -> str:
    """Snapshot cohérent de la DB (VACUUM INTO : sûr sous WAL, DB compactée).

    Renvoie le chemin d'un fichier temporaire à servir puis supprimer."""
    conn = db.get_connection()
    dest = Path(tempfile.mkdtemp(prefix="nwol_export_")) / (
        time.strftime("meta-capp-backup-%Y%m%d-%H%M%S") + ".db"
    )
    conn.execute("VACUUM INTO ?", (str(dest),))
    os.chmod(dest, 0o600)
    return str(dest)


def import_db(content: bytes | bytearray, *, path_allowed: Callable[[str], bool]) -> dict:
    """Restaure une sauvegarde (étapes dans l'en-tête du module).

    `path_allowed` est la garde S2 des imports (`server/security`) : un fichier
    présent sur le disque, qu'un document restauré désigne, doit la passer.

    Lève RestoreRefused (BackupTooNew compris) si la sauvegarde est refusée."""
    if not content or len(content) > MAX_IMPORT_BYTES:
        raise RestoreRefused("backup_size", "data.import_size")
    if bytes(content[: len(SQLITE_MAGIC)]) != SQLITE_MAGIC:
        raise RestoreRefused("backup_not_sqlite", "data.import_not_sqlite")

    workdir = Path(tempfile.mkdtemp(prefix="nwol_import_"))
    try:
        candidate = workdir / "candidate.db"
        _write_private(candidate, content)
        _prepare(candidate, path_allowed)
        rebuilt = workdir / "rebuilt.db"
        _rebuild(candidate, rebuilt)
        safety = _replace_live_database(rebuilt)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    _forget_document_caches()
    logger.info("Base restaurée depuis une sauvegarde (copie de sécurité : %s).", safety)
    return {"restored": True, "safety_backup": safety}


def _write_private(path: Path, content: bytes | bytearray) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as out:
        out.write(content)


def _prepare(candidate: Path, path_allowed: Callable[[str], bool]) -> None:
    """Étapes 2 à 4, sur la copie de la sauvegarde."""
    conn = sqlite3.connect(str(candidate))
    try:
        conn.row_factory = sqlite3.Row
        # Les expressions de son schéma (colonnes générées, valeurs par défaut)
        # n'appellent que des fonctions sans effet.
        conn.execute("PRAGMA trusted_schema=OFF")
        _check_container(conn)
        try:
            _drop_code(conn)
            conn.execute("PRAGMA foreign_keys=ON")
            upgrade_schema(conn)
            paths = [row[0] for row in conn.execute("SELECT path FROM documents")]
        except Exception as exc:
            # Une table à qui manque une colonne, une migration qui bute sur
            # une donnée : la base ne pourrait pas servir.
            logger.warning("Sauvegarde refusée, migration impossible : %s", exc)
            raise _unusable() from exc
    finally:
        conn.close()
    _check_document_paths(paths, path_allowed)


def _check_container(conn: sqlite3.Connection) -> None:
    """Étape 2. Les tables virtuelles d'abord : leur module lirait le contenu
    piégé de leurs tables annexes dès la vérification d'intégrité. L'application
    n'en crée aucune. `rootpage = 0` les désigne quelle que soit l'écriture de
    leur `CREATE`."""
    try:
        virtual = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND "
            "(rootpage IS NULL OR rootpage = 0 OR sql LIKE '%virtual%table%') LIMIT 1"
        ).fetchone()
        if virtual is not None:
            raise _unusable()
        ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
        has_docs = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='documents'"
        ).fetchone()
    except sqlite3.DatabaseError as exc:
        raise RestoreRefused("backup_corrupt", "data.import_corrupt") from exc
    if ok != "ok":
        raise RestoreRefused("backup_corrupt", "data.import_corrupt")
    if has_docs is None:
        raise RestoreRefused("backup_no_schema", "data.import_no_schema")
    try:
        version = read_schema_version(conn)
    except (ValueError, sqlite3.Error) as exc:
        # Une vue, un texte, une table sans colonne `version`…
        raise RestoreRefused("backup_bad_version", "data.import_bad_version") from exc
    if version is not None and version > migrations.TARGET_SCHEMA_VERSION:
        raise BackupTooNew()


def _drop_code(conn: sqlite3.Connection) -> None:
    """Étape 3 : les triggers et les vues de la sauvegarde. L'application n'en
    définit aucun : ce qui s'exécuterait à l'écriture d'une ligne (trigger) ou à
    sa lecture (vue) vient d'ailleurs, et ne doit pas tourner pendant la
    migration de la copie."""
    objects = conn.execute(
        "SELECT type, name FROM sqlite_master WHERE type IN ('trigger', 'view')"
    ).fetchall()
    for kind, name in objects:
        keyword = "TRIGGER" if kind == "trigger" else "VIEW"
        conn.execute(f"DROP {keyword} IF EXISTS {_quoted(name)}")
    conn.commit()


def _check_document_paths(paths: list, path_allowed: Callable[[str], bool]) -> None:
    """Étape 4 : les fichiers que la sauvegarde fera ouvrir.

    - un chemin réseau ou de périphérique : refus, sur tous les systèmes. Sous
      Windows, lister la bibliothèque contactait l'hôte nommé, avec les
      identifiants de l'utilisateur ;
    - le chemin d'un autre système, ou un fichier absent : gardé. Le document
      s'affiche introuvable, et « Localiser le fichier » repasse par S2 ;
    - un fichier présent : il passe la garde S2 des imports, sauf nos propres
      copies (envois du navigateur, document de démonstration). Sinon, refus :
      l'application n'aurait jamais importé ce fichier.

    Un fichier qu'on ne peut pas même examiner (protection de la vie privée de
    macOS) est gardé : il ne sera pas lu davantage plus tard."""
    from services import onboarding, uploads

    demo = os.path.normcase(onboarding.working_copy_path())
    for path in paths:
        if not isinstance(path, str) or "\x00" in path or is_network_path(path):
            raise _unsafe_path()
        if not is_local_absolute(path):
            continue
        try:
            os.stat(path)
        except (OSError, ValueError):
            continue
        if os.path.normcase(path) == demo or uploads.is_upload(path):
            continue
        try:
            allowed = path_allowed(path)
        except OSError:
            allowed = False
        if not allowed:
            raise _unsafe_path()


def _rebuild(candidate: Path, rebuilt: Path) -> None:
    """Étape 5 : une base neuve, construite par le code de l'application, où
    l'on recopie les données des tables de l'application. Tous les noms des
    requêtes viennent de son schéma à elle : la sauvegarde ne fournit que des
    valeurs. Une donnée qui ne tient pas dans ce schéma (colonne obligatoire
    absente, contrainte violée) fait refuser la sauvegarde."""
    page_size = _page_size(db.get_connection())
    conn = _new_database(rebuilt, page_size)
    try:
        conn.execute("ATTACH DATABASE ? AS restored", (str(candidate),))
        with conn:
            for table in _app_tables(conn):
                if table == "schema_version":
                    continue
                theirs = set(_columns(conn, "restored", table))
                shared = ", ".join(_quoted(c) for c in _columns(conn, "main", table) if c in theirs)
                # Une ligne écrite par une migration (préréglages) : la copie
                # migrée l'a aussi, ou l'élève l'avait supprimée.
                conn.execute(f"DELETE FROM main.{_quoted(table)}")
                if shared:
                    conn.execute(
                        f"INSERT INTO main.{_quoted(table)} ({shared}) "
                        f"SELECT {shared} FROM restored.{_quoted(table)}"
                    )
        if _max_identifier(conn) >= _MAX_PLAUSIBLE_ID:
            raise _unusable()
    except sqlite3.Error as exc:
        logger.warning("Sauvegarde refusée, données hors du schéma : %s", exc)
        raise _unusable() from exc
    finally:
        conn.close()


def _replace_live_database(rebuilt: Path) -> str | None:
    """Étape 6. Renvoie le chemin de la copie de sécurité."""
    live = db.get_connection()
    safety = _take_safety_copy(live)
    _cancel_generations()
    try:
        _swap(rebuilt, live)
    except sqlite3.Error as exc:
        # L'API backup écrit en une transaction : rien n'a changé.
        logger.error("Remplacement de la base impossible : %s", exc)
        raise RestoreRefused("backup_failed", "data.import_failed") from exc
    try:
        complete_schema(live)
    except Exception as exc:
        logger.exception("Base restaurée impossible à mettre en service : retour à la copie de sécurité")
        try:
            if safety is None:
                raise RuntimeError("aucune copie de sécurité") from exc
            _swap(Path(safety), live)
        except Exception:
            logger.critical("Copie de sécurité non remise : %s", safety, exc_info=True)
            raise RestoreRefused("backup_not_recovered", "data.import_not_recovered") from exc
        raise RestoreRefused("backup_failed", "data.import_failed") from exc
    return safety


def _take_safety_copy(live: sqlite3.Connection) -> str | None:
    """La base en service, copiée avant d'être remplacée :
    `nwol.db.pre-import-<date>-<heure>`.

    Même soin que les copies d'avant migration (db/backups.py) : fichier créé
    VIDE en 0600 avant que SQLite y écrive (jamais lisible par un autre compte,
    pas même un instant), sous un nom provisoire, synchronisé, puis renommé.
    Une seule copie est gardée, celle d'avant la DERNIÈRE restauration :
    l'ancienne n'est effacée qu'une fois la nouvelle complète. Si la copie
    échoue (disque plein…), pas de restauration. VACUUM INTO et non une copie
    du fichier : en WAL, les dernières écritures vivent dans `nwol.db-wal`."""
    if not os.path.isfile(db.DB_PATH):
        return None
    final = db.DB_PATH + time.strftime(SAFETY_BACKUP_MARK + "%Y%m%d-%H%M%S")
    partial = final + _PARTIAL
    try:
        _discard_safety_backups(partial_only=True)
        os.close(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        if live.in_transaction:
            live.commit()  # VACUUM est impossible dans une transaction
        live.execute("VACUUM INTO ?", (partial,))
        with open(partial, "rb+") as copy:
            os.fsync(copy.fileno())
        _discard_safety_backups(partial_only=False, keep=partial)
        os.replace(partial, final)
    except (OSError, sqlite3.Error) as exc:
        try:
            os.unlink(partial)
        except OSError:
            pass
        logger.error("Copie de sécurité impossible avant une restauration : %s", exc)
        raise RestoreRefused("backup_safety_failed", "data.import_safety_failed") from exc
    return final


def purge_all_data() -> dict:
    """Effacement total (S10/RGPD) : toutes les données personnelles — contenu
    de la base (profil, Q&R, documents, flashcards…), caches de pages et logs.

    La base n'est pas vidée table par table : elle est REMPLACÉE par une base
    neuve et vide, par l'API backup (les connexions des autres fils restent
    valides). Un trigger, une vue, une table ou une contrainte qu'une
    restauration aurait plantés ne survivent donc pas, et ne peuvent ni bloquer
    l'effacement ni garder des lignes (B3). Les compteurs d'identifiants sont
    gardés : un travail de fond qui écrit encore pour un document effacé ne
    tombe jamais sur un nouveau document. `initialize_schema()` re-seede ensuite
    l'utilisateur par défaut."""
    live = db.get_connection()
    counters = _identifier_counters(live)
    workdir = Path(tempfile.mkdtemp(prefix="nwol_purge_"))
    try:
        fresh = workdir / "fresh.db"
        conn = _new_database(fresh, _page_size(live))
        try:
            tables = len(_app_tables(conn))
            _keep_counters(conn, counters)
            conn.commit()
        finally:
            conn.close()
        _cancel_generations()
        _swap(fresh, live)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    # En WAL, la base neuve vit dans `nwol.db-wal` jusqu'au prochain point de
    # contrôle : on le force, journal tronqué, pour que l'effacement soit fait
    # sur le disque et pas seulement aux yeux de SQLite.
    live.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    _discard_safety_backups()
    # Les copies prises avant chaque montée de version (db/backups.py) : des
    # doubles complets des données, comme la copie de sécurité ci-dessus.
    backups.discard_all()

    shutil.rmtree(ASSETS_DIR, ignore_errors=True)
    # Copies des documents envoyés depuis le navigateur : des données de
    # l'étudiant comme les autres (les fichiers ouverts par chemin ne sont
    # jamais à nous, on n'y touche pas).
    from services import uploads

    uploads.discard_all()
    log_dir = Path(LOG_FILE).parent
    if log_dir.is_dir():
        for f in log_dir.glob(glob.escape(Path(LOG_FILE).name) + "*"):
            try:
                f.unlink()
            except OSError:  # pragma: no cover - log ouvert (Windows)
                pass

    initialize_schema()
    _forget_document_caches()
    logger.info("Effacement total des données effectué (%d tables remises à neuf).", tables)
    return {"purged": True, "tables": tables}


def _identifier_counters(conn: sqlite3.Connection) -> dict[str, int]:
    """Les compteurs AUTOINCREMENT de la base, s'ils sont plausibles."""
    try:
        rows = conn.execute("SELECT name, seq FROM sqlite_sequence").fetchall()
    except sqlite3.Error:
        return {}
    return {
        name: seq
        for name, seq in rows
        if isinstance(name, str) and type(seq) is int and 0 < seq < _MAX_PLAUSIBLE_ID
    }


def _keep_counters(conn: sqlite3.Connection, counters: dict[str, int]) -> None:
    tables = set(_app_tables(conn))
    for name, seq in counters.items():
        if name not in tables:
            continue
        updated = conn.execute(
            "UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = ?", (seq, name)
        ).rowcount
        if not updated:
            conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (name, seq))


def _new_database(path: Path, page_size: int) -> sqlite3.Connection:
    """Une base vide au schéma de l'application, créée en 0600. Ses clés
    étrangères sont coupées : les données y arrivent dans n'importe quel ordre.
    Même taille de page que la base en service : l'API backup l'exige en WAL."""
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA trusted_schema=OFF")
    conn.execute(f"PRAGMA page_size={int(page_size)}")
    upgrade_schema(conn)
    conn.execute("PRAGMA foreign_keys=OFF")
    return conn


def _swap(source: Path, live: sqlite3.Connection) -> None:
    """Remplace tout le contenu de la base en service par celui de `source`.

    L'API backup copie en une seule transaction : en cas d'échec, rien n'a
    changé. Les connexions des autres fils restent valides et voient la
    nouvelle base."""
    src = sqlite3.connect(Path(source).absolute().as_uri() + "?mode=ro", uri=True)
    try:
        if live.in_transaction:
            live.commit()
        src.backup(live)
    finally:
        src.close()


def _app_tables(conn: sqlite3.Connection) -> list[str]:
    return [
        row[0]
        for row in conn.execute(
            "SELECT name FROM main.sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name"
        )
    ]


def _columns(conn: sqlite3.Connection, schema: str, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f"PRAGMA {schema}.table_info({_quoted(table)})")]


def _max_identifier(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute("SELECT MAX(seq) FROM main.sqlite_sequence").fetchone()
    except sqlite3.Error:
        return 0
    value = row[0] if row else None
    return value if type(value) is int else 0


def _page_size(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA page_size").fetchone()[0])


def _quoted(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _cancel_generations() -> None:
    from llm.ollama_client import cancel_pending_generations

    for domain in _LLM_DOMAINS:
        cancel_pending_generations(domain)


def _forget_document_caches() -> None:
    """Ce qui a été lu des documents de la base remplacée, gardé en mémoire et
    rangé par identifiant : un document de la nouvelle base peut reprendre le
    même identifiant."""
    from services import library, pdf_rag, reader_find

    library.forget_all_page_texts()
    reader_find.forget_all()
    pdf_rag.clear_index()


def _discard_safety_backups(*, partial_only: bool = False, keep: str | None = None) -> None:
    """Efface les copies de sécurité laissées par `import_db` (seulement les
    copies inachevées si `partial_only`), sauf `keep`."""
    current = Path(db.DB_PATH)
    kept = Path(keep).name if keep else None
    for path in current.parent.glob(glob.escape(current.name) + SAFETY_BACKUP_MARK + "*"):
        if (partial_only and not path.name.endswith(_PARTIAL)) or path.name == kept:
            continue
        try:
            path.unlink()
        except OSError:  # pragma: no cover - fichier verrouillé (Windows)
            logger.warning("Copie de sécurité non effacée : %s", path.name)


def export_logs() -> str | None:
    """Zip des fichiers de logs (rotation comprise) pour partage volontaire
    (support / diagnostic). Renvoie None s'il n'y a aucun log."""
    log_dir = Path(LOG_FILE).parent
    if not log_dir.is_dir():
        return None
    files = sorted(p for p in log_dir.iterdir() if p.is_file() and p.name.startswith(Path(LOG_FILE).name))
    if not files:
        return None
    dest = Path(tempfile.mkdtemp(prefix="nwol_logs_")) / (
        time.strftime("meta-capp-logs-%Y%m%d-%H%M%S") + ".zip"
    )
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f, arcname=f.name)
    os.chmod(dest, 0o600)
    return str(dest)
