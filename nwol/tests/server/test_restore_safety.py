"""B3 — restauration sûre et effacement complet (pistes du run-3).

Une sauvegarde à restaurer peut venir de n'importe qui : l'élève choisit le
fichier, mais son contenu est celui d'un autre. Chaque test part d'une piste du
run-3 (`~/security-audit-skill/meta-capp-oss/run-3/NEEDS-VALIDATION.md`) et la
reproduit sur une base isolée, avec des données factices et des fichiers sous
`tmp_path`. Chacun a été vérifié contre le code d'avant B3 : il y échoue.
"""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import stat
import tempfile
from pathlib import Path

import pytest

POSIX_ONLY = pytest.mark.skipif(os.name == "nt", reason="modes de fichier POSIX")


def _insert_document(path: str, filename: str = "cours.pdf") -> int:
    import db

    conn = db.get_connection()
    with conn:
        cur = conn.execute(
            "INSERT INTO documents (path, filename, page_count) VALUES (?, ?, ?)", (path, filename, 3)
        )
    return int(cur.lastrowid)


def _export(client, tmp_path, name: str = "sauvegarde.db") -> Path:
    path = tmp_path / name
    path.write_bytes(client.get("/api/data/export").content)
    return path


def _forge(path: Path, script: str = "", sql: str = "", params: tuple = ()) -> bytes:
    """Modifie une sauvegarde comme le ferait son auteur, avec sqlite3."""
    conn = sqlite3.connect(str(path))
    try:
        if script:
            conn.executescript(script)
        if sql:
            conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()
    return path.read_bytes()


def _objects(conn) -> set[tuple[str, str]]:
    return {(row[0], row[1]) for row in conn.execute("SELECT type, name FROM sqlite_master")}


def _filenames() -> list[str]:
    import db

    return sorted(row[0] for row in db.get_connection().execute("SELECT filename FROM documents"))


# ── Piste : un document de démonstration forgé fait effacer un fichier ─────────


def test_a_restored_demo_setting_never_deletes_a_file_of_the_user(client, tmp_path, make_pdf):
    """`onboarding_doc_id` et la ligne qu'il désigne viennent de la sauvegarde :
    au démarrage suivant, `reconcile_demo_document` effaçait le fichier de cette
    ligne, n'importe lequel."""
    from services.onboarding import reconcile_demo_document

    victim = Path(make_pdf(tmp_path / "mon-cours.pdf", ["Mon cours, rien à voir avec la visite."]))
    backup = _export(client, tmp_path)
    _forge(
        backup,
        sql="INSERT INTO documents (id, path, filename, page_count, extraction_engine) "
        "VALUES (4242, ?, 'mon-cours.pdf', 1, 'pdfium_scroll')",
        params=(str(victim),),
    )
    content = _forge(backup, sql="INSERT OR REPLACE INTO app_settings (key, value) VALUES ('onboarding_doc_id', '4242')")
    assert client.post("/api/data/import", content=content).status_code == 200

    reconcile_demo_document()  # ce que fait le lifespan au démarrage suivant

    assert victim.exists()
    # Ce n'était pas le document de démonstration : il reste dans la
    # bibliothèque, seul le réglage part.
    assert [doc["id"] for doc in client.get("/api/library/documents").json()] == [4242]


def test_the_tour_cannot_delete_a_file_named_by_a_restored_setting(client, tmp_path, make_pdf):
    """Même piste, par la route de la visite guidée (sans paramètre)."""
    victim = Path(make_pdf(tmp_path / "notes.pdf", ["Mes notes."]))
    backup = _export(client, tmp_path)
    _forge(
        backup,
        sql="INSERT INTO documents (id, path, filename, page_count) VALUES (77, ?, 'notes.pdf', 1)",
        params=(str(victim),),
    )
    content = _forge(backup, sql="INSERT OR REPLACE INTO app_settings (key, value) VALUES ('onboarding_doc_id', '77')")
    assert client.post("/api/data/import", content=content).status_code == 200

    assert client.delete("/api/onboarding/demo").status_code in (200, 204)
    assert victim.exists()


# ── Piste : des triggers restaurés survivent et se réarment ────────────────────


def test_a_restored_trigger_or_view_never_reaches_the_live_database(client, tmp_path):
    """Un trigger BEFORE INSERT sur `user` se déclenchait à chaque démarrage
    (`INSERT OR IGNORE` de l'utilisateur par défaut, vérifié avec SQLite 3.53)."""
    import db
    from db.schema import initialize_schema

    backup = _export(client, tmp_path)
    content = _forge(
        backup,
        script="""
            CREATE TRIGGER rearm BEFORE INSERT ON user BEGIN
                INSERT OR REPLACE INTO app_settings (key, value) VALUES ('marker', '1');
            END;
            CREATE TRIGGER keep BEFORE DELETE ON flashcards BEGIN SELECT RAISE(IGNORE); END;
            CREATE VIEW espion AS SELECT path FROM documents;
        """,
    )
    assert client.post("/api/data/import", content=content).status_code == 200

    conn = db.get_connection()
    assert conn.execute("SELECT name FROM sqlite_master WHERE type IN ('trigger', 'view')").fetchall() == []
    initialize_schema()  # le démarrage suivant
    assert conn.execute("SELECT 1 FROM app_settings WHERE key = 'marker'").fetchone() is None


def test_a_restored_backup_keeps_only_the_tables_of_the_app(client, tmp_path):
    """Une table inconnue, une contrainte ajoutée à une table de l'appli : la
    base restaurée a exactement le schéma de l'application, et les données."""
    import db

    before = _objects(db.get_connection())
    _insert_document(str(tmp_path / "absent.pdf"), "a-garder.pdf")
    backup = _export(client, tmp_path)
    content = _forge(
        backup,
        script="""
            CREATE TABLE sqliteXkeep (v);
            INSERT INTO sqliteXkeep VALUES ('copie');
            CREATE TABLE "a""b" (x);
            CREATE INDEX etranger ON documents(filename);
        """,
    )
    assert client.post("/api/data/import", content=content).status_code == 200

    assert _objects(db.get_connection()) == before
    assert _filenames() == ["a-garder.pdf"]


def test_a_backup_with_a_virtual_table_is_refused_before_it_is_read(client, tmp_path):
    backup = _export(client, tmp_path)
    try:
        content = _forge(backup, script="CREATE VIRTUAL TABLE notes USING fts5(body);")
    except sqlite3.OperationalError:
        pytest.skip("SQLite sans FTS5")
    res = client.post("/api/data/import", content=content)
    assert res.status_code == 400
    assert res.json()["code"] == "backup_unusable"


# ── Piste : une base que l'appli ne peut pas migrer bloquait tout démarrage ─────


def test_a_backup_the_app_cannot_migrate_is_refused_and_changes_nothing(client, tmp_path):
    """`pages_cache` sans `page_number` : l'index du schéma échouait APRÈS que
    la base en service avait été écrasée, et chaque démarrage échouait ensuite."""
    _insert_document(str(tmp_path / "absent.pdf"), "mon-cours.pdf")
    backup = _export(client, tmp_path)
    content = _forge(
        backup,
        script="""
            DROP TABLE pages_cache;
            CREATE TABLE pages_cache (id INTEGER PRIMARY KEY, document_id INTEGER);
            DELETE FROM documents;
        """,
    )
    res = client.post("/api/data/import", content=content)
    assert res.status_code == 400
    assert res.json()["code"] == "backup_unusable"
    assert _filenames() == ["mon-cours.pdf"]


def test_a_backup_whose_documents_have_no_path_is_refused_cleanly(client, tmp_path):
    """Une table `documents` refaite sans sa colonne `path` : un refus, et non
    une erreur 500 au moment de vérifier les chemins."""
    backup = _export(client, tmp_path)
    content = _forge(
        backup,
        script="""
            PRAGMA foreign_keys=OFF;
            DROP TABLE documents;
            CREATE TABLE documents (id INTEGER PRIMARY KEY, filename TEXT);
        """,
    )
    res = client.post("/api/data/import", content=content)
    assert res.status_code == 400
    assert res.json()["code"] == "backup_unusable"


def test_a_database_whose_schema_cannot_be_completed_gets_the_refusal_screen(tmp_path, monkeypatch):
    """Une base laissée ainsi par une restauration d'avant B3 : le serveur
    démarre, et dit que la base ne s'ouvre pas, au lieu de ne jamais répondre."""
    from fastapi.testclient import TestClient

    import db
    from db import close_connection
    from db.schema import initialize_schema
    from server.app import create_app

    close_connection()
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "nwol.db"))
    initialize_schema()
    db.get_connection().executescript(
        "DROP TABLE pages_cache; CREATE TABLE pages_cache (id INTEGER PRIMARY KEY, document_id INTEGER);"
    )
    close_connection()

    with TestClient(create_app(), base_url="http://127.0.0.1:8756") as client:
        client.headers["host"] = "127.0.0.1:8756"
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/health/database").json()["state"] == "unavailable"
        assert client.get("/api/library/documents").status_code == 503
    close_connection()


def test_a_restore_that_fails_once_in_service_puts_the_previous_data_back(client, tmp_path, monkeypatch):
    """Dernière étape (données de référence) en échec : la copie de sécurité
    revient d'elle-même, et l'élève retrouve ses données d'avant."""
    from db import quiz_questions

    _insert_document(str(tmp_path / "avant.pdf"), "avant.pdf")
    backup = _export(client, tmp_path)
    content = _forge(backup, sql="UPDATE documents SET filename = 'restaure.pdf'")

    def disk_full() -> None:
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(quiz_questions, "seed_static_questions", disk_full)
    res = client.post("/api/data/import", content=content)
    assert res.status_code == 400
    assert res.json()["code"] == "backup_failed"
    assert _filenames() == ["avant.pdf"]


# ── Piste : la copie de sécurité naissait lisible par les autres comptes ───────


@POSIX_ONLY
def test_the_safety_copy_is_never_readable_by_other_accounts(client, tmp_path):
    """Observé PENDANT la copie (`VACUUM INTO`), et pas seulement après :
    SQLite créait le fichier en 0644, resserré à 0600 une fois rempli."""
    import db
    from services import data_export

    _insert_document(str(tmp_path / "absent.pdf"))
    content = _export(client, tmp_path).read_bytes()
    folder = Path(db.DB_PATH).parent
    seen: list[int] = []

    def watch() -> int:
        for path in folder.glob("nwol.db.pre-import-*"):
            try:
                seen.append(stat.S_IMODE(path.stat().st_mode))
            except FileNotFoundError:
                pass
        return 0

    conn = db.get_connection()  # celle du fil du test, que le service reprend
    old_umask = os.umask(0o022)
    conn.set_progress_handler(watch, 200)
    try:
        data_export.import_db(content)
    finally:
        conn.set_progress_handler(None, 1)
        os.umask(old_umask)
    assert seen
    assert set(seen) == {0o600}
    copies = list(folder.glob("nwol.db.pre-import-*"))
    assert len(copies) == 1 and not copies[0].name.endswith(".partial")


# ── Pistes : chemins restaurés (UNC sous Windows, fichiers hors S2) ────────────


NETWORK_PATHS = [
    r"\\attacker.example\s\cours.pdf",
    "//attacker.example/s/cours.pdf",
    r"\\?\UNC\attacker.example\s\cours.pdf",
    r"\??\UNC\attacker.example\s\cours.pdf",
    r"\\.\pipe\cours",
    "/\\attacker.example\\s\\cours.pdf",
    # Chemins de périphérique que Windows normalise : `..` y retire le lecteur
    # et mène au partage. Seul `\\?\C:\…` écrit tel quel reste local
    # (relectures de B3).
    "//?/C:/../UNC/attacker.example/s/cours.pdf",
    r"\\?/C:/../UNC/attacker.example/s/cours.pdf",
    r"/\?\C:\..\UNC\attacker.example\s\cours.pdf",
    "//?/C:/../GLOBALROOT/Device/Mup/attacker.example/s/cours.pdf",
]


def _names_the_attacker(path, forged: str = "") -> bool:
    """Oracle littéral, indépendant du classeur testé : le chemin forgé tel
    quel, ou tout chemin qui nomme l'hôte de l'attaquant."""
    text = os.fspath(path)
    return text == forged or "attacker.example" in text


@pytest.mark.parametrize("forged", NETWORK_PATHS)
def test_a_restored_network_path_is_kept_but_never_examined(client, tmp_path, monkeypatch, forged):
    """Sous Windows, examiner `\\hôte\…` (stat, realpath) contacte l'hôte avec
    les identifiants de l'utilisateur. Un vrai document peut être sur un partage
    (Fichier ▸ Ouvrir ne passe pas par S2) : il est gardé, mais marqué, et
    l'application ne l'examine plus, ni à la restauration ni en listant."""
    from utils.paths import is_network_path

    backup = _export(client, tmp_path)
    content = _forge(
        backup,
        sql="INSERT INTO documents (path, filename, page_count) VALUES (?, 'cours.pdf', 1)",
        params=(forged,),
    )
    real_stat, real_realpath = os.stat, os.path.realpath

    def examined(path) -> bool:
        return is_network_path(os.fspath(path)) or _names_the_attacker(path, forged)

    def guarded_stat(path, *args, **kwargs):
        assert not examined(path), f"chemin réseau examiné : {path!r}"
        return real_stat(path, *args, **kwargs)

    def guarded_realpath(path, *args, **kwargs):
        assert not examined(path), f"chemin réseau résolu : {path!r}"
        return real_realpath(path, *args, **kwargs)

    # Contexte local : `monkeypatch.undo()` défairait aussi l'isolement de la
    # base posé par la fixture `client`.
    with monkeypatch.context() as patched:
        patched.setattr(os, "stat", guarded_stat)
        patched.setattr(os.path, "realpath", guarded_realpath)
        res = client.post("/api/data/import", content=content)
        assert res.status_code == 200
        assert res.json()["unverified_documents"] == 1
        docs = client.get("/api/library/documents").json()
    assert [doc["file_missing"] for doc in docs] == [True]


def test_reopening_a_marked_document_gives_it_back_its_history(client, tmp_path, make_pdf):
    """Rouvrir le fichier (Fichier ▸ Ouvrir un document, même contenu) relie le
    document marqué à son chemin, au lieu d'en créer un doublon vierge."""
    from services.orchestrator import import_pdf
    from services.relink import file_digest

    pdf = Path(make_pdf(tmp_path / "partage.pdf", ["Cours rangé sur le partage."]))
    backup = _export(client, tmp_path)
    content = _forge(
        backup,
        sql="INSERT INTO documents (id, path, filename, page_count, content_hash) VALUES (31, ?, 'partage.pdf', 1, ?)",
        params=(r"\\serveur\partage\partage.pdf", file_digest(str(pdf))),
    )
    assert client.post("/api/data/import", content=content).json()["unverified_documents"] == 1
    assert import_pdf(str(pdf))["id"] == 31
    docs = client.get("/api/library/documents").json()
    assert [(doc["id"], doc["file_missing"]) for doc in docs] == [(31, False)]


ATTACKER_SHARE = r"\\attacker.example\s\cours.pdf"


def _redefine_documents(path: Path, before: str, after: str) -> None:
    """Refait la table `documents` de la sauvegarde avec un autre schéma, comme
    son auteur le peut : `before` → `after` dans son `CREATE TABLE`."""
    conn = sqlite3.connect(str(path))
    try:
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='documents'").fetchone()[0]
        forged = re.sub(before, after, sql, count=1)
        assert forged != sql, sql
        conn.executescript(
            "PRAGMA foreign_keys=OFF; ALTER TABLE documents RENAME TO documents_old; "
            + forged + "; DROP TABLE documents_old;"
        )
        conn.commit()
    finally:
        conn.close()


def _no_network_path_is_ever_examined(client, monkeypatch, content: bytes):
    """Restaure, puis liste la bibliothèque : aucun chemin réseau ne doit être
    examiné, et chacun doit être marqué dans la base en service."""
    import db
    from utils.paths import is_network_path, is_unverified

    examined: list[str] = []
    real_stat = os.stat

    def guarded_stat(path, *args, **kwargs):
        if is_network_path(os.fspath(path)) or _names_the_attacker(path):
            examined.append(os.fspath(path))
        return real_stat(path, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(os, "stat", guarded_stat)
        res = client.post("/api/data/import", content=content)
        client.get("/api/library/documents")
        client.get("/api/library/recent")
    paths = [row[0] for row in db.get_connection().execute("SELECT path FROM documents")]
    assert examined == []
    raw = [p for p in paths if (is_network_path(p) or _names_the_attacker(p)) and not is_unverified(p)]
    assert not raw, paths
    return res


@pytest.mark.parametrize(
    "schema",
    [
        ("id INT PRIMARY KEY"),          # pas un alias de rowid : NULL accepté
        ("id INTEGER UNIQUE"),           # pas de clé primaire du tout
    ],
)
def test_a_null_document_id_cannot_dodge_the_network_mark(client, tmp_path, monkeypatch, schema):
    """Relectures de B3 : le marquage se faisait dans le schéma de la
    sauvegarde. `WHERE id = NULL` n'y touchait aucune ligne, puis la base neuve
    donnait un identifiant au NULL — et le chemin réseau entrait, brut."""
    backup = _export(client, tmp_path)
    _redefine_documents(backup, r"id\s+INTEGER PRIMARY KEY AUTOINCREMENT", schema)
    content = _forge(
        backup,
        sql="INSERT INTO documents (id, path, filename, page_count) VALUES (NULL, ?, 'cours.pdf', 1)",
        params=(ATTACKER_SHARE,),
    )
    res = _no_network_path_is_ever_examined(client, monkeypatch, content)
    assert res.status_code == 200 and res.json()["unverified_documents"] == 1


def test_a_conflict_clause_cannot_dodge_the_network_mark(client, tmp_path, monkeypatch):
    """`ON CONFLICT IGNORE` et une ligne leurre déjà marquée : l'UPDATE du
    marquage était ignoré sans erreur dans le schéma de la sauvegarde."""
    backup = _export(client, tmp_path)
    _redefine_documents(backup, r"path\s+TEXT UNIQUE NOT NULL", "path TEXT UNIQUE ON CONFLICT IGNORE NOT NULL")
    content = _forge(
        backup,
        script=(
            "INSERT INTO documents (id, path, filename, page_count) VALUES (1, '%s', 'cours.pdf', 1);"
            "INSERT INTO documents (id, path, filename, page_count) VALUES (2, '<unverified>%s', 'leurre.pdf', 1);"
        ) % (ATTACKER_SHARE, ATTACKER_SHARE),
    )
    res = _no_network_path_is_ever_examined(client, monkeypatch, content)
    assert res.status_code == 200 and res.json()["unverified_documents"] == 2


def test_a_forged_mark_never_hides_a_raw_network_path(client, tmp_path, monkeypatch):
    """Une marque d'une autre forme, ou celle d'un autre document : elle est
    refaite au nom de SON document, jamais prise pour la preuve d'un marquage."""
    import db

    backup = _export(client, tmp_path)
    content = _forge(
        backup,
        script=(
            "INSERT INTO documents (id, path, filename, page_count) VALUES (7, '<unverified:9>%s', 'a.pdf', 1);"
            "INSERT INTO documents (id, path, filename, page_count) VALUES (9, '%s', 'b.pdf', 1);"
        ) % (ATTACKER_SHARE, ATTACKER_SHARE),
    )
    res = _no_network_path_is_ever_examined(client, monkeypatch, content)
    assert res.status_code == 200
    rows = dict(db.get_connection().execute("SELECT id, path FROM documents").fetchall())
    assert rows == {7: f"<unverified:7>{ATTACKER_SHARE}", 9: f"<unverified:9>{ATTACKER_SHARE}"}


def test_the_learners_own_backup_with_a_reopened_share_document_is_restored(client, tmp_path):
    """Un document du partage marqué par une restauration, puis le même fichier
    rouvert après sa mise à jour (autre empreinte, donc un nouveau document au
    même chemin). Une marque identique pour les deux heurtait `UNIQUE(path)` :
    la propre sauvegarde de l'élève était refusée."""
    import db
    from utils.paths import mark_unverified

    share = r"\\serveur\partage\cours.pdf"
    conn = db.get_connection()
    with conn:
        conn.execute(
            "INSERT INTO documents (id, path, filename, page_count, content_hash) VALUES (1, ?, 'cours.pdf', 3, 'ancien')",
            (mark_unverified(share, 1),),
        )
        conn.execute(
            "INSERT INTO documents (id, path, filename, page_count, content_hash) VALUES (2, ?, 'cours.pdf', 4, 'nouveau')",
            (share,),
        )
    res = client.post("/api/data/import", content=_export(client, tmp_path).read_bytes())
    assert res.status_code == 200, res.json()
    assert res.json()["unverified_documents"] == 2


@pytest.mark.parametrize("version", [1, 20, 34, 40])
def test_an_older_development_database_is_restored(client, tmp_path, monkeypatch, version):
    """Une base d'avant la première version publiée (schéma 43) : les tables
    de départ d'aujourd'hui (`SCHEMA_SQL`), puis les migrations jusqu'à
    `version`. Une approximation : ces tables-là ont leur forme actuelle. Les
    sauvegardes des versions publiées ont leur forme exacte (test suivant)."""
    from db import migrations
    from db.schema import SCHEMA_SQL, ensure_default_user

    path = tmp_path / f"v{version}.db"
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    with monkeypatch.context() as patched:
        patched.setattr(migrations, "TARGET_SCHEMA_VERSION", version)
        with conn:
            conn.executescript(SCHEMA_SQL)
            migrations.run_migrations(conn)
            ensure_default_user(conn)
    with conn:
        conn.execute(
            "INSERT INTO documents (path, filename, page_count) VALUES (?, 'ancien.pdf', 2)",
            (str(tmp_path / "absent.pdf"),),
        )
    conn.close()

    res = client.post("/api/data/import", content=path.read_bytes())

    assert res.status_code == 200, res.json()
    assert _filenames() == ["ancien.pdf"]


RELEASED_SCHEMAS = sorted(
    (Path(__file__).resolve().parents[1] / "fixtures" / "released_schemas").glob("schema-*.sql")
)


@pytest.mark.parametrize("schema", RELEASED_SCHEMAS, ids=lambda p: p.stem)
def test_a_backup_of_each_released_version_is_restored(client, tmp_path, schema):
    """La sauvegarde d'une version publiée, à la forme exacte de son schéma
    (copie figée de `schema_reference.sql` à son tag) : migrée puis recopiée,
    rien ne lui manque, ses données arrivent, son chemin réseau est marqué
    (relecture des invariants de B3)."""
    import db

    version = int(schema.stem.split("-")[1])
    absent = str(tmp_path / "ancien.pdf")
    path = tmp_path / f"{schema.stem}.db"
    conn = sqlite3.connect(str(path))
    try:
        with conn:
            conn.executescript(schema.read_text(encoding="utf-8"))
            conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
            conn.execute("INSERT INTO user (id, name) VALUES (1, 'Élève')")
            conn.execute(
                "INSERT INTO login_streak (user_id, streak, last_study_day) VALUES (1, 4, '2026-08-01')"
            )
            conn.execute(
                "INSERT INTO documents (id, path, filename, page_count) VALUES (1, ?, 'partage.pdf', 2)",
                (ATTACKER_SHARE,),
            )
            conn.execute(
                "INSERT INTO documents (id, path, filename, page_count) VALUES (2, ?, 'ancien.pdf', 2)",
                (absent,),
            )
            conn.execute(
                "INSERT INTO reading_sessions (id, document_id, user_id, duration_s) VALUES (5, 2, 1, 600)"
            )
    finally:
        conn.close()

    res = client.post("/api/data/import", content=path.read_bytes())

    assert res.status_code == 200, res.json()
    assert res.json()["unverified_documents"] == 1
    live = db.get_connection()
    assert dict(live.execute("SELECT id, path FROM documents").fetchall()) == {
        1: f"<unverified:1>{ATTACKER_SHARE}",
        2: absent,
    }
    session = live.execute("SELECT document_id, duration_s FROM reading_sessions WHERE id = 5").fetchone()
    assert tuple(session) == (2, 600)
    streak = live.execute("SELECT streak, last_study_day FROM login_streak WHERE user_id = 1").fetchone()
    assert tuple(streak) == (4, "2026-08-01")


def test_released_schemas_are_all_frozen():
    """Chaque schéma publié a sa copie figée : 43 (v0.1.0), 45 (v0.2.0),
    46 (v0.2.1 à v0.2.4), 47 (v0.2.5 à v0.2.8). Une version publiée avec un
    nouveau schéma ajoute la sienne."""
    assert [int(p.stem.split("-")[1]) for p in RELEASED_SCHEMAS] == [43, 45, 46, 47]


def test_marks_are_unique_per_document_and_keep_the_original_path():
    from utils.paths import is_unverified, mark_unverified, unverified_original

    share = r"\\serveur\partage\cours.pdf"
    first, second = mark_unverified(share, 1), mark_unverified(share, 2)
    assert first != second and is_unverified(first) and is_unverified(second)
    assert unverified_original(first) == unverified_original(second) == share
    assert mark_unverified(first, 5) == f"<unverified:5>{share}"  # refaite, jamais empilée
    assert unverified_original(f"<unverified>{share}") == share  # forme des premiers commits de B3
    assert unverified_original("/home/eleve/cours.pdf") == "/home/eleve/cours.pdf"


@pytest.mark.parametrize(
    "forged", ["../../../../../../etc/hosts", "cours.pdf", r"\Windows\win.ini", "C:cours.pdf"]
)
def test_a_backup_with_a_relative_path_is_refused(client, tmp_path, forged):
    """Un chemin absolu sur aucun système se lirait par rapport au dossier
    courant du serveur ; l'application n'en écrit jamais (run-3, relecture)."""
    _insert_document(str(tmp_path / "absent.pdf"), "mon-cours.pdf")
    backup = _export(client, tmp_path)
    content = _forge(
        backup,
        sql="INSERT INTO documents (path, filename, page_count) VALUES (?, 'cours.pdf', 1)",
        params=(forged,),
    )
    res = client.post("/api/data/import", content=content)
    assert res.status_code == 400
    assert res.json()["code"] == "backup_unsafe_path"
    assert _filenames() == ["mon-cours.pdf"]


def test_a_backup_pointing_at_something_that_is_not_a_document_is_refused(client, tmp_path):
    """Présent sur le disque, mais ni PDF ni fichier de code, ou un dossier :
    l'application n'en a jamais ouvert de tel."""
    not_a_document = tmp_path / "cles.bin"
    not_a_document.write_bytes(b"\x00secret")
    folder = tmp_path / "dossier.pdf"
    folder.mkdir()
    for target in (not_a_document, folder):
        backup = _export(client, tmp_path, name=f"{target.stem}.db")
        content = _forge(
            backup,
            sql="INSERT INTO documents (path, filename, page_count) VALUES (?, 'cours.pdf', 1)",
            params=(str(target),),
        )
        res = client.post("/api/data/import", content=content)
        assert res.status_code == 400, target
        assert res.json()["code"] == "backup_unsafe_path"


def test_a_document_outside_the_home_folder_is_kept(client, tmp_path, make_pdf, monkeypatch):
    """Fichier ▸ Ouvrir un document et la ligne de commande importent sans la
    garde S2 : un PDF sur une clé USB ou sur `D:\\` est un vrai document, et sa
    sauvegarde doit se restaurer (relecture invariants-reviewer)."""
    monkeypatch.delenv("NWOL_IMPORT_ROOTS", raising=False)
    elsewhere = Path(tempfile.mkdtemp())
    try:
        pdf = Path(make_pdf(elsewhere / "cle-usb.pdf", ["Hors du dossier personnel."]))
        backup = _export(client, tmp_path)
        content = _forge(
            backup,
            sql="INSERT INTO documents (path, filename, page_count) VALUES (?, 'cle-usb.pdf', 1)",
            params=(str(pdf),),
        )
        assert client.post("/api/data/import", content=content).status_code == 200
        docs = client.get("/api/library/documents").json()
        assert [(doc["filename"], doc["file_missing"]) for doc in docs] == [("cle-usb.pdf", False)]
    finally:
        shutil.rmtree(elsewhere, ignore_errors=True)


def test_missing_files_and_paths_of_another_system_are_kept(client, tmp_path, make_pdf):
    """Une vraie sauvegarde, restaurée sur une autre machine : ses fichiers sont
    ailleurs, ou n'existent plus. Les documents restent, introuvables, et
    « Localiser le fichier » repassera par S2."""
    present = Path(make_pdf(tmp_path / "present.pdf", ["Là."]))
    foreign = "/Users/eleve/Cours/physique.pdf" if os.name == "nt" else r"C:\Users\eleve\Cours\physique.pdf"
    backup = _export(client, tmp_path)
    for path, name in (
        (str(present), "present.pdf"),
        (str(tmp_path / "parti.pdf"), "parti.pdf"),
        (foreign, "physique.pdf"),
    ):
        content = _forge(
            backup,
            sql="INSERT INTO documents (path, filename, page_count) VALUES (?, ?, 1)",
            params=(path, name),
        )
    assert client.post("/api/data/import", content=content).status_code == 200
    docs = {doc["filename"]: doc["file_missing"] for doc in client.get("/api/library/documents").json()}
    assert docs == {"present.pdf": False, "parti.pdf": True, "physique.pdf": True}


@pytest.mark.parametrize(
    "forged",
    [r"\\attacker.example\s\cours.pdf", "//attacker.example/s/cours.pdf", r"\??\UNC\h\s\c.pdf"],
)
def test_the_import_rule_refuses_a_network_path_without_resolving_it(monkeypatch, forged):
    """S2 résolvait le chemin (`realpath`) avant de le refuser : sous Windows,
    c'était déjà contacter l'hôte."""
    from server import security

    def no_resolution(*_args, **_kwargs):
        raise AssertionError("chemin réseau résolu")

    monkeypatch.setattr(security.os.path, "realpath", no_resolution)
    assert security.import_path_allowed(forged) is False


def test_the_import_rule_follows_the_one_rule_of_what_the_app_opens(tmp_path, monkeypatch):
    """`code_reader.is_openable` est LA règle de ce que l'appli ouvre : S2 la
    suit au lieu de garder sa propre copie (relecture des invariants de B3)."""
    from server import security
    from services import code_reader

    monkeypatch.setenv(security.IMPORT_ROOTS_ENV, str(tmp_path))
    book = tmp_path / "livre.epub"
    book.write_bytes(b"PK\x03\x04")
    script = tmp_path / "exercice.py"
    script.write_text("print(1)\n", encoding="utf-8")
    assert security.import_path_allowed(str(book)) is False
    assert security.import_path_allowed(str(script)) is True

    monkeypatch.setattr(code_reader, "is_openable", lambda path: path.endswith(".epub"))
    assert security.import_path_allowed(str(book)) is True
    assert security.import_path_allowed(str(script)) is False


@pytest.mark.parametrize(
    ("path", "network"),
    [
        (r"\\hote\partage\x.pdf", True),
        ("//hote/partage/x.pdf", True),
        (r"\/hote/partage/x.pdf", True),
        (r"  \\hote\partage\x.pdf", True),
        (r"\\?\UNC\hote\partage\x.pdf", True),
        (r"\\.\pipe\x", True),
        (r"\??\C:\x.pdf", True),
        # Normalisés par Windows, `..` y retire le lecteur (relectures de B3).
        ("//?/C:/../UNC/hote/partage/x.pdf", True),
        (r"\\?/C:/../UNC/hote/partage/x.pdf", True),
        (r"/\?\C:\..\UNC\hote\partage\x.pdf", True),
        # Jamais pris pour local : l'application n'écrit ni l'un ni l'autre.
        ("//?/C:/Users/eleve/x.pdf", True),
        (r"\\?\C:\..\UNC\hote\partage\x.pdf", True),
        (r"\\?\C:\Users\eleve\x.pdf", False),
        (r"C:\Users\eleve\x.pdf", False),
        ("/home/eleve/x.pdf", False),
        ("cours.pdf", False),
        (None, False),
    ],
)
def test_network_paths_are_recognised_by_their_text(path, network):
    from utils.paths import is_network_path

    assert is_network_path(path) is network


def test_object_types_written_by_hand_are_refused(client, tmp_path):
    """SQLite accepte `TRIGGER` ou `TABLE` écrits d'une autre casse dans
    `sqlite_master` ; les gardes, qui comparent en minuscules, ne les voyaient
    pas : le trigger survivait, une table virtuelle passait (relecture /security-review)."""
    backup = _export(client, tmp_path)
    _forge(backup, script="CREATE TRIGGER t BEFORE INSERT ON user BEGIN SELECT 1; END;")
    content = _forge(
        backup,
        script="""
            PRAGMA writable_schema=ON;
            UPDATE sqlite_master SET type = 'TRIGGER' WHERE type = 'trigger';
            PRAGMA writable_schema=OFF;
        """,
    )
    res = client.post("/api/data/import", content=content)
    assert res.status_code == 400
    assert res.json()["code"] == "backup_unusable"


def test_orphan_rows_are_dropped_or_detached(client, tmp_path):
    """Une ligne qui désigne un document absent se rattachait au prochain
    document qui reprenait son identifiant. Traitée comme SQLite l'aurait fait :
    chapitre effacé (CASCADE), flashcard gardée mais détachée (SET NULL)."""
    import db

    backup = _export(client, tmp_path)
    content = _forge(
        backup,
        script="""
            INSERT INTO chapters (document_id, title, page_start) VALUES (999, 'Chapitre planté', 1);
            INSERT INTO flashcards (user_id, document_id, front, back) VALUES (1, 999, 'Recto', 'Verso');
        """,
    )
    assert client.post("/api/data/import", content=content).status_code == 200
    conn = db.get_connection()
    assert conn.execute("SELECT COUNT(*) FROM chapters").fetchone()[0] == 0
    assert [tuple(row) for row in conn.execute("SELECT front, document_id FROM flashcards")] == [("Recto", None)]
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_orphans_follow_the_schema_and_never_wipe_the_learner(client, tmp_path):
    """SET DEFAULT (`reading_sessions.user_id`) remet la valeur par défaut au
    lieu d'effacer la séance ; et une sauvegarde sans utilisateur par défaut ne
    fait pas effacer tout ce qui le référence (17 clés étrangères)."""
    import db

    backup = _export(client, tmp_path)
    content = _forge(
        backup,
        script="""
            PRAGMA foreign_keys=OFF;
            INSERT INTO documents (id, path, filename, page_count) VALUES (5, '/absent/cours.pdf', 'cours.pdf', 3);
            INSERT INTO reading_sessions (document_id, user_id) VALUES (5, 7);
            INSERT INTO flashcards (user_id, front, back) VALUES (1, 'Recto', 'Verso');
            DELETE FROM metacog_profile;
            DELETE FROM user;
        """,
    )
    assert client.post("/api/data/import", content=content).status_code == 200
    conn = db.get_connection()
    assert [tuple(row) for row in conn.execute("SELECT document_id, user_id FROM reading_sessions")] == [(5, 1)]
    assert conn.execute("SELECT front FROM flashcards").fetchall()[0][0] == "Recto"
    assert conn.execute("SELECT COUNT(*) FROM user WHERE id = 1").fetchone()[0] == 1
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_a_restore_never_gives_an_identifier_twice(client, tmp_path):
    """Compteurs de la sauvegarde ET de la base en service, au plus haut : ni
    un document supprimé de la sauvegarde, ni un document de la base remplacée
    ne revoient leur identifiant."""
    import db

    backup = _export(client, tmp_path)
    content = _forge(backup, sql="INSERT OR REPLACE INTO sqlite_sequence (name, seq) VALUES ('documents', 50)")
    conn = db.get_connection()
    with conn:
        conn.execute("UPDATE sqlite_sequence SET seq = 80 WHERE name = 'documents'")
        if conn.execute("SELECT changes()").fetchone()[0] == 0:
            conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('documents', 80)")
    assert client.post("/api/data/import", content=content).status_code == 200
    assert _insert_document(str(tmp_path / "nouveau.pdf"), "nouveau.pdf") > 80


def test_a_safety_copy_that_cannot_be_made_stops_the_restore(client, tmp_path, monkeypatch):
    from db import backups

    _insert_document(str(tmp_path / "avant.pdf"), "avant.pdf")
    content = _forge(_export(client, tmp_path), sql="UPDATE documents SET filename = 'restaure.pdf'")

    def disk_full(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(backups, "write_private_copy", disk_full)
    res = client.post("/api/data/import", content=content)
    assert res.status_code == 400
    assert res.json()["code"] == "backup_safety_failed"
    assert _filenames() == ["avant.pdf"]


def test_a_restore_whose_rollback_fails_closes_the_database(client, tmp_path, monkeypatch):
    """Ni la base restaurée, complète, ni l'ancienne : l'application ne sert
    plus rien jusqu'au prochain démarrage, au lieu d'une base à moitié prête."""
    from db import quiz_questions
    from services import data_export

    content = _export(client, tmp_path).read_bytes()

    def disk_full() -> None:
        raise sqlite3.OperationalError("database or disk is full")

    real_swap = data_export._swap
    calls: list[Path] = []

    def swap_once(source, live):
        calls.append(Path(source))
        if len(calls) > 1:
            raise sqlite3.OperationalError("disk I/O error")
        real_swap(source, live)

    monkeypatch.setattr(quiz_questions, "seed_static_questions", disk_full)
    monkeypatch.setattr(data_export, "_swap", swap_once)
    res = client.post("/api/data/import", content=content)
    assert res.status_code == 400
    assert res.json()["code"] == "backup_not_recovered"
    # Un état à part : « rien n'a été modifié » serait faux, la base a été remplacée.
    assert client.get("/api/health/database").json()["state"] == "restore_unfinished"
    refused = client.get("/api/library/documents")
    assert refused.status_code == 503 and refused.json()["code"] == "db_restore_unfinished"


# ── Piste : « Tout effacer » bloqué, ou incomplet, par une base restaurée ──────


@pytest.mark.parametrize(
    "planted",
    [
        "CREATE TRIGGER stop BEFORE DELETE ON documents BEGIN SELECT RAISE(ABORT, 'non'); END;",
        'CREATE TABLE "a""b" (x); INSERT INTO "a""b" VALUES (1);',
        "CREATE TRIGGER keep BEFORE DELETE ON documents BEGIN SELECT RAISE(IGNORE); END;",
        "CREATE TABLE sqliteXkeep (v); "
        "CREATE TRIGGER copy AFTER DELETE ON documents BEGIN INSERT INTO sqliteXkeep VALUES (old.filename); END;",
        "CREATE TRIGGER rearm BEFORE INSERT ON user BEGIN "
        "INSERT OR REPLACE INTO app_settings (key, value) VALUES ('marker', '1'); END;",
    ],
)
def test_erase_everything_leaves_nothing_a_restore_planted(client, tmp_path, planted):
    """Ce qu'une restauration d'avant B3 a pu planter dans la base en service :
    l'effacement échouait, ou gardait des lignes en répondant « tout effacé »."""
    import db

    before = _objects(db.get_connection())
    _insert_document(str(tmp_path / "absent.pdf"), "secret-perso.pdf")
    db.get_connection().executescript(planted)

    res = client.post("/api/data/purge", json={"confirm": "EFFACER"})
    assert res.status_code == 200
    assert res.json()["purged"] is True

    conn = db.get_connection()
    assert conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0
    assert _objects(conn) == before
    assert conn.execute("SELECT 1 FROM app_settings WHERE key = 'marker'").fetchone() is None
    assert conn.execute("SELECT COUNT(*) FROM user").fetchone()[0] == 1
    assert b"secret-perso" not in Path(db.DB_PATH).read_bytes()


def test_erase_everything_keeps_identifiers_increasing(client, tmp_path):
    """Un travail de fond qui écrit encore pour un document effacé ne doit pas
    tomber sur un nouveau document du même identifiant."""
    first = _insert_document(str(tmp_path / "a.pdf"), "a.pdf")
    assert client.post("/api/data/purge", json={"confirm": "EFFACER"}).status_code == 200
    assert _insert_document(str(tmp_path / "b.pdf"), "b.pdf") > first


def test_restore_and_erase_forget_what_was_kept_in_memory(client, tmp_path):
    """Les caches rangés par identifiant de document : la nouvelle base peut
    redonner le même identifiant à un autre document."""
    from services import library, pdf_rag, reader_find

    def fill() -> None:
        library._PAGE_TEXT_CACHE[(1, 1)] = (0.0, "texte d'un document remplacé")
        pdf_rag._INDEX_CACHE[1] = {"chunks": []}
        reader_find._INDEX[1] = {"pages": []}

    def empty() -> bool:
        return not library._PAGE_TEXT_CACHE and not pdf_rag._INDEX_CACHE and not reader_find._INDEX

    content = _export(client, tmp_path).read_bytes()
    fill()
    assert client.post("/api/data/import", content=content).status_code == 200
    assert empty()
    fill()
    assert client.post("/api/data/purge", json={"confirm": "EFFACER"}).status_code == 200
    assert empty()


# ── Piste : fichiers dérivés lisibles par les autres comptes (Linux) ───────────


@POSIX_ONLY
def test_the_data_folder_is_made_private_even_if_it_exists(tmp_path):
    from config.settings import make_private_dir

    created = tmp_path / "neuf" / "Meta-Capp"
    old_umask = os.umask(0o022)
    try:
        make_private_dir(created)
        existing = tmp_path / "ancien"
        existing.mkdir(mode=0o755)
        os.chmod(existing, 0o755)
        make_private_dir(existing)
    finally:
        os.umask(old_umask)
    assert stat.S_IMODE(created.stat().st_mode) == 0o700
    assert stat.S_IMODE(existing.stat().st_mode) == 0o700


@POSIX_ONLY
def test_the_log_is_owner_only_rotations_included(tmp_path):
    import logging

    from config.logging_config import PrivateRotatingFileHandler

    log = tmp_path / "logs" / "nwol.log"
    log.parent.mkdir()
    log.write_text("ancienne ligne\n")
    os.chmod(log, 0o644)
    old_umask = os.umask(0o022)
    try:
        handler = PrivateRotatingFileHandler(str(log), maxBytes=64, backupCount=2, encoding="utf-8")
        logger = logging.getLogger("test.b3.rotation")
        logger.propagate = False
        logger.addHandler(handler)
        try:
            for i in range(10):
                logger.warning("ligne %s : document « cours de physique »", i)
        finally:
            logger.removeHandler(handler)
            handler.close()
    finally:
        os.umask(old_umask)
    files = sorted(log.parent.iterdir())
    assert len(files) >= 2
    assert {stat.S_IMODE(f.stat().st_mode) for f in files} == {0o600}


@POSIX_ONLY
def test_rendered_pages_are_owner_only(tmp_path, monkeypatch, make_pdf):
    from pdf_viewer import page_renderer

    monkeypatch.setattr(page_renderer, "ASSETS_DIR", str(tmp_path / "assets"))
    pdf = make_pdf(tmp_path / "cours.pdf", ["Page une."])
    old_umask = os.umask(0o022)
    try:
        png = Path(page_renderer.render_page(pdf, 1, zoom=0.5))
    finally:
        os.umask(old_umask)
    assert stat.S_IMODE(png.stat().st_mode) == 0o600
    assert stat.S_IMODE(png.parent.stat().st_mode) == 0o700


@POSIX_ONLY
def test_a_new_database_is_born_owner_only(tmp_path, monkeypatch):
    """Créée en 0600 AVANT que SQLite l'ouvre, et non resserrée après."""
    import db

    db.close_connection()
    path = tmp_path / "neuve.db"
    monkeypatch.setattr(db, "DB_PATH", str(path))
    modes: list[int | None] = []
    real_connect = sqlite3.connect

    def watching_connect(target, *args, **kwargs):
        if target == str(path):
            modes.append(stat.S_IMODE(path.stat().st_mode) if path.exists() else None)
        return real_connect(target, *args, **kwargs)

    monkeypatch.setattr(db.sqlite3, "connect", watching_connect)
    old_umask = os.umask(0o022)
    try:
        db.get_connection()
    finally:
        os.umask(old_umask)
        db.close_connection()
    assert modes == [0o600]


@POSIX_ONLY
def test_an_existing_backups_folder_is_made_private(client):
    import db
    from db import backups

    folder = Path(db.DB_PATH).parent / "backups"
    folder.mkdir(mode=0o755)
    os.chmod(folder, 0o755)
    backups.backup_before_migration(db.get_connection(), 47)
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700


def test_the_restore_body_is_bounded(client, monkeypatch):
    from services import data_export

    monkeypatch.setattr(data_export, "MAX_IMPORT_BYTES", 1024)
    res = client.post("/api/data/import", content=b"SQLite format 3\x00" + b"x" * 4096)
    assert res.status_code == 400
    assert res.json()["code"] == "backup_size"
