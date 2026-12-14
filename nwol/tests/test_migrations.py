# Tests des migrations SQLite (trou 🔴 de l'audit : aucun test jusqu'ici).
import pytest


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    """DB vide isolée (même mécanique que le fixture `client` serveur)."""
    import db

    db.close_connection()
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "nwol.db"))
    yield
    db.close_connection()


def _schema_version(conn) -> int:
    row = conn.execute("SELECT version FROM schema_version ORDER BY version DESC LIMIT 1").fetchone()
    return int(row["version"]) if row else 0


def test_initialize_schema_reaches_target_version(fresh_db):
    from config.settings import DB_SCHEMA_VERSION
    from db import get_connection
    from db.schema import initialize_schema

    initialize_schema()
    assert _schema_version(get_connection()) == DB_SCHEMA_VERSION


def test_initialize_schema_is_idempotent(fresh_db):
    from config.settings import DB_SCHEMA_VERSION
    from db import get_connection
    from db.schema import initialize_schema

    initialize_schema()
    initialize_schema()  # relance -> aucune erreur, version inchangée
    assert _schema_version(get_connection()) == DB_SCHEMA_VERSION


def test_rerun_preserves_existing_data(fresh_db):
    from db import get_connection
    from db.schema import initialize_schema

    initialize_schema()
    conn = get_connection()
    with conn:
        conn.execute(
            "INSERT INTO documents (path, filename, page_count) VALUES (?, ?, ?)",
            ("/tmp/doc.pdf", "doc.pdf", 12),
        )
    initialize_schema()
    row = get_connection().execute("SELECT filename, page_count FROM documents").fetchone()
    assert row["filename"] == "doc.pdf"
    assert row["page_count"] == 12


def test_connection_sets_busy_timeout(fresh_db):
    # F2 : get_connection() doit poser busy_timeout (anti « database is locked »).
    from db import get_connection

    timeout = get_connection().execute("PRAGMA busy_timeout").fetchone()[0]
    assert int(timeout) >= 5000


# ── v35 : module langues, méthode feuilleton (plan D22) ──────────────────────

V35_TABLES = (
    "lang_program_points", "lang_script_units", "lang_placement_items", "lang_story_bibles",
    "lang_story_arcs", "lang_episodes", "lang_runs", "lang_run_steps", "lang_reveal_events",
    "lang_item_attempts", "lang_second_wave_ratings", "lang_lexicon", "lang_script_progress",
    "lang_program_progress", "lang_level_history", "lang_vocalized_forms", "lang_reports",
    "lang_daily_activity", "lang_weekly_analysis",
)
V35_PROFILE_COLUMNS = (
    "flow", "episode_n", "program_order", "ladder_step", "interests_json", "onboarding_done",
    "second_wave_started", "last_bilan_episode_n", "force_respiration", "replay_queue_json",
)


def _tables(conn) -> set[str]:
    return {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_v35_creates_every_feuilleton_table(fresh_db):
    from db import get_connection
    from db.schema import initialize_schema

    initialize_schema()
    conn = get_connection()
    assert set(V35_TABLES) <= _tables(conn)
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(lang_profiles)")}
    assert set(V35_PROFILE_COLUMNS) <= columns


def test_v35_upgrades_a_populated_v34_database_without_touching_it(fresh_db, monkeypatch):
    """Une base v34 avec un profil de langue hérité : la migration ajoute les
    tables et colonnes, ne perd rien, et laisse le profil sur le flux hérité
    (le passage au feuilleton se fait au premier accès, pas en migration)."""
    from db import get_connection, migrations
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 34)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
    assert _schema_version(conn) == 34
    assert "lang_episodes" not in _tables(conn)
    with conn:
        conn.execute("INSERT INTO lang_profiles (user_id, language, level, placement_done) VALUES (1, 'espagnol', 'B1', 1)")
        conn.execute(
            "INSERT INTO flashcards (user_id, front, back, language, source, dedup_key) "
            "VALUES (1, 'maison en espagnol', 'casa', 'espagnol', 'lang_vocab', 'k1')"
        )
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 35)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)  # rejouée : aucune erreur, rien ne change
    assert _schema_version(conn) == 35
    profile = conn.execute("SELECT * FROM lang_profiles WHERE language='espagnol'").fetchone()
    assert profile["level"] == "B1" and profile["placement_done"] == 1
    assert profile["flow"] == "legacy" and profile["episode_n"] == 0
    assert conn.execute("SELECT COUNT(*) FROM flashcards").fetchone()[0] == 1
    assert set(V35_TABLES) <= _tables(conn)


# ── v36 : langue d'explication du feuilleton (§ 14, n° 14) ───────────────────

def test_v36_gives_existing_profiles_french_explanations(fresh_db, monkeypatch):
    """Un profil feuilleton déjà écrit en français le reste : la colonne
    `explain_lang` arrive avec 'fr' par défaut, et la migration rejouée ne
    change rien."""
    from db import get_connection, migrations
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 35)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
        conn.execute("INSERT INTO lang_profiles (user_id, language, flow, episode_n) VALUES (1, 'espagnol', 'feuilleton', 4)")
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 36)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)
    assert _schema_version(conn) == 36
    profile = conn.execute("SELECT * FROM lang_profiles WHERE language='espagnol'").fetchone()
    assert profile["explain_lang"] == "fr" and profile["flow"] == "feuilleton" and profile["episode_n"] == 4


# ── v38 : séances de pratique (quiz, langues) ────────────────────────────────

def test_v38_adds_practice_sessions_without_touching_reading_history(fresh_db, monkeypatch):
    """Une base v37 avec une lecture finalisée : la migration ajoute la table des
    séances de pratique, sa courbe de jauges, les réponses de quiz, et rattache
    `metacog_history` et `session_reflections` — sans rien perdre, rejouable."""
    from db import get_connection, migrations
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 37)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
        conn.execute("INSERT OR IGNORE INTO metacog_profile (user_id) VALUES (1)")
        conn.execute(
            "INSERT INTO metacog_history (user_id, criterion, value_before, value_after, session_score, alpha) "
            "VALUES (1, 'retention', 50, 60, 70, 0.5)"
        )
    assert "practice_sessions" not in _tables(conn)
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 38)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)  # rejouée : aucune erreur, rien ne change
    assert _schema_version(conn) == 38
    assert {"practice_sessions", "practice_session_gauges", "quiz_session_answers"} <= _tables(conn)
    for table in ("metacog_history", "session_reflections"):
        columns = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        assert "practice_session_id" in columns
    row = conn.execute("SELECT * FROM metacog_history").fetchone()
    assert row["value_after"] == 60 and row["practice_session_id"] is None


# ── v39 : une matière par langue ─────────────────────────────────────────────

def test_v39_spreads_the_old_languages_subject(fresh_db, monkeypatch):
    """« langues » disparaît : le vocabulaire anglais du catalogue et la maîtrise
    qu'il a mesurée passent à « anglais », un document de langue prend la langue
    qu'il nomme, et toute matière écrite autrement que sa clé la rejoint —
    fusion comprise. Rejouée, la migration ne change plus rien."""
    from db import get_connection, migrations
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 38)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
        conn.execute(
            "INSERT INTO quiz_static_questions (question, answer, category) "
            "VALUES ('Que signifie « to borrow » ?', 'Emprunter', 'langues')"
        )
        for path, filename, subject, summary in (
            ("/tmp/a.pdf", "Spanish_basics.pdf", "langues", ""),
            ("/tmp/b.pdf", "notes.pdf", "langues", "Des notes."),
            ("/tmp/c.pdf", "demo.pdf", "Informatique", ""),
            ("/tmp/d.pdf", "demo-en.pdf", "Computer science", ""),
            ("/tmp/e.pdf", "cours.pdf", "physique", ""),
        ):
            conn.execute(
                "INSERT INTO documents (path, filename, page_count, subject, auto_summary) "
                "VALUES (?, ?, 1, ?, ?)",
                (path, filename, subject, summary),
            )
        conn.executemany(
            "INSERT INTO subject_profile (user_id, subject, level, questions_count, correct_count) "
            "VALUES (1, ?, ?, ?, ?)",
            [("langues", 75.0, 12, 9), ("Informatique", 40.0, 2, 1), ("informatique", 80.0, 2, 2)],
        )
        conn.executemany(
            "INSERT INTO subject_history (user_id, subject, value_before, value_after, source) "
            "VALUES (1, ?, 50, 60, 'quiz')",
            [("langues",), ("langues",), ("Informatique",)],
        )

    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 39)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)
    assert _schema_version(conn) == 39

    assert [r["category"] for r in conn.execute("SELECT category FROM quiz_static_questions")] == ["anglais"]
    subjects = dict(conn.execute("SELECT filename, subject FROM documents").fetchall())
    assert subjects == {
        "Spanish_basics.pdf": "espagnol",
        "notes.pdf": "culture",
        "demo.pdf": "informatique",
        "demo-en.pdf": "informatique",
        "cours.pdf": "physique",
    }
    profile = {r["subject"]: r for r in conn.execute("SELECT * FROM subject_profile")}
    assert set(profile) == {"anglais", "informatique"}
    assert profile["anglais"]["level"] == 75.0 and profile["anglais"]["questions_count"] == 12
    # Fusion : effectifs additionnés, niveau pondéré par les questions.
    assert profile["informatique"]["questions_count"] == 4
    assert profile["informatique"]["correct_count"] == 3
    assert profile["informatique"]["level"] == 60.0
    history = [r["subject"] for r in conn.execute("SELECT subject FROM subject_history ORDER BY id")]
    assert history == ["anglais", "anglais", "informatique"]


# ── v40 : leçon du point, expression écrite, traductions montrées ────────────

def test_v40_adds_lessons_writings_and_line_reveals(fresh_db, monkeypatch):
    """Une base v39 avec un profil et une séance : la migration ajoute les trois
    tables sans rien toucher, rejouable ; une séance n'a qu'une expression
    écrite, et une traduction montrée ne se compte qu'une fois par passe."""
    import sqlite3

    from db import get_connection, migrations
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 39)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
        conn.execute("INSERT INTO lang_profiles (user_id, language, flow, episode_n) VALUES (1, 'espagnol', 'feuilleton', 2)")
        conn.execute("INSERT INTO lang_runs (profile_id, mode, plan_json, status, study_date) "
                     "VALUES (1, 'episode', '{}', 'completed', '2026-10-01')")
        conn.execute("INSERT INTO lang_episodes (profile_id, episode_n, kind, format, ladder_step, params_json, status) "
                     "VALUES (1, 1, 'normal', 'dialogue', 0, '{}', 'played')")
    assert not {"lang_point_lessons", "lang_writings", "lang_line_reveals"} & _tables(conn)
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 40)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)  # rejouée : aucune erreur, rien ne change
    assert _schema_version(conn) == 40
    assert {"lang_point_lessons", "lang_writings", "lang_line_reveals"} <= _tables(conn)
    assert conn.execute("SELECT episode_n FROM lang_profiles").fetchone()[0] == 2

    from db import lang_episode_db as store

    first = store.create_writing(1, 1, 1, task={"kind": "message"}, text="Hola", checks=None, status="pending")
    assert store.create_writing(1, 1, 1, task={}, text="otra", checks=None, status="pending") == first
    assert store.get_writing(first)["text"] == "Hola"
    with pytest.raises(sqlite3.IntegrityError):
        with conn:
            conn.execute("INSERT INTO lang_writings (profile_id, run_id, task_json) VALUES (1, 1, '{}')")
    events = [{"episode_id": 1, "line_idx": 0, "pass": "lecture", "via": "line"}]
    assert store.add_line_reveals(1, events) == 1 and store.add_line_reveals(1, events) == 0
    store.save_point_lesson("espagnol", "es.a1.saludos", "fr", status="ready", lesson={"rule": "r"},
                            point_hash="h1", model="m", attempts=1, generation={})
    store.save_point_lesson("espagnol", "es.a1.saludos", "fr", status="ready", lesson={"rule": "r2"},
                            point_hash="h2", model="m", attempts=2, generation={})
    lesson = store.get_point_lesson("espagnol", "es.a1.saludos", "fr")
    assert lesson["lesson"] == {"rule": "r2"} and lesson["point_hash"] == "h2"
    assert store.get_point_lesson("espagnol", "es.a1.saludos", "en") is None


# ── v41 : la matière des cartes, plus de carte automatique à renvoi ─────────

def test_v41_keeps_the_subject_and_purges_auto_cards_that_need_the_document(fresh_db, monkeypatch):
    """Une base v40 avec quatre cartes : la migration ajoute `flashcards.subject`
    et supprime la seule carte AUTOMATIQUE qui renvoie au document. Une carte
    automatique autonome reste ; une carte manuelle reste même si elle renvoie
    au document — l'élève l'a voulue telle quelle. Le sas qui la référençait
    n'est pas perdu (`ON DELETE SET NULL`). Rejouable."""
    from db import get_connection, migrations
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 40)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
        cards = {
            "auto_ref": ("When does transfer learning fail, according to the text?", "Always.", "auto"),
            "auto_back_ref": ("Which algorithm is the most stable?", "Reptile, as shown in Table 3.5.", "auto"),
            "auto_ok": ("What is transfer learning?", "Reusing a trained model.", "auto"),
            "manual_ref": ("Quels biais sont mentionnés dans le texte ?", "Fuites.", "manual"),
        }
        ids = {}
        for name, (front, back, source) in cards.items():
            ids[name] = conn.execute(
                "INSERT INTO flashcards (user_id, front, back, source, dedup_key) VALUES (1, ?, ?, ?, ?)",
                (front, back, source, name),
            ).lastrowid
        conn.execute("INSERT INTO documents (path, filename, page_count) VALUES ('/tmp/a.pdf', 'a.pdf', 1)")
        conn.execute("INSERT INTO reading_sessions (document_id) VALUES (1)")
        conn.execute(
            "INSERT INTO session_warmup_cards (session_id, position, card_id, front_ms, back_ms, "
            "front_pace, back_pace) VALUES (1, 0, ?, 1000, 1000, 'ok', 'ok')",
            (ids["auto_ref"],),
        )
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 41)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)  # rejouée : aucune erreur, rien ne change
    assert _schema_version(conn) == 41

    columns = {r["name"] for r in conn.execute("PRAGMA table_info(flashcards)")}
    assert "subject" in columns
    remaining = {r["id"] for r in conn.execute("SELECT id FROM flashcards")}
    assert remaining == {ids["auto_ok"], ids["manual_ref"]}
    warmup = conn.execute("SELECT card_id FROM session_warmup_cards").fetchone()
    assert warmup is not None and warmup["card_id"] is None


def test_v42_adds_the_run_intervals_without_touching_the_runs(fresh_db, monkeypatch):
    """Une base v41 avec une séance de langue : la migration crée
    `lang_run_pace` sans toucher à la séance. Un intervalle renvoyé dans un
    second lot ne se double pas (`started_ms`), et il part avec sa séance.
    Rejouable."""
    from db import get_connection, migrations
    from db import lang_episode_db as store
    from db.lang_db import get_or_create_lang_profile
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 41)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
    profile_id = int(get_or_create_lang_profile(1, "espagnol")["id"])
    run_id = store.create_run(profile_id, mode="episode", plan={"steps": []}, episode_id=None,
                              second_wave_episode_id=None, absence_days=None, study_date="2026-10-11")

    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 42)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)  # rejouée : aucune erreur, rien ne change
    assert _schema_version(conn) == 42
    assert store.get_run(run_id)["mode"] == "episode"

    row = {"step": "lecture", "origin": "open", "started_ms": 1_760_000_000_000,
           "elapsed_s": 700.0, "idle_s": 500.0, "at_s": 90.0}
    assert store.add_pace(run_id, [row]) == 1
    assert store.add_pace(run_id, [row]) == 0
    assert [(r["step"], r["origin"], r["idle_s"]) for r in store.get_pace(run_id)] == [("lecture", "open", 500.0)]
    with conn:
        conn.execute("DELETE FROM lang_runs WHERE id = ?", (run_id,))
    assert store.get_pace(run_id) == []


def test_v43_gives_the_lexicon_the_meaning_of_its_lemmas(fresh_db, monkeypatch):
    """Une base v42 avec un verbe au lexique : la migration ajoute
    `lang_lexicon.lemma_translation` sans toucher au mot — sa traduction dans
    le texte reste celle de la bulle. Le sens du lemme viendra du prochain
    épisode qui le glose, et il ne remplace jamais un sens déjà connu.
    Rejouable."""
    from db import get_connection, migrations
    from db import lang_episode_db as store
    from db.lang_db import get_or_create_lang_profile
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 42)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
    profile_id = int(get_or_create_lang_profile(1, "espagnol")["id"])
    with conn:
        conn.execute(
            "INSERT INTO lang_lexicon (profile_id, form, lemma, translation, pos) "
            "VALUES (?, 'Tenemos', 'tener', 'Nous avons', 'verbe')",
            (profile_id,),
        )

    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 43)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)  # rejouée : aucune erreur, rien ne change
    assert _schema_version(conn) == 43
    row = store.get_lexeme(profile_id, "tener")
    assert (row["form"], row["translation"], row["lemma_translation"]) == ("Tenemos", "Nous avons", None)

    entry = {"form": "tengo", "lemma": "tener", "translation": "j'ai", "pos": "verbe"}
    store.insert_lexeme(profile_id, {**entry, "lemma_translation": "avoir"}, 2)
    store.insert_lexeme(profile_id, {**entry, "lemma_translation": "posséder"}, 3)
    row = store.get_lexeme(profile_id, "tener")
    assert (row["form"], row["translation"], row["lemma_translation"]) == ("Tenemos", "Nous avons", "avoir")


def test_v44_adds_the_bookmark_without_converting_positions(fresh_db, monkeypatch):
    """Une base v43 avec un document lu jusqu'à la page 12 : la migration ajoute
    `documents.bookmark_page` à NULL. La dernière page vue reste une position
    passive — la convertir en marque-page poserait à la place de l'élève un
    repère qu'il n'a pas choisi. Rejouable."""
    from db import get_connection, migrations
    from db.documents import get_document, set_bookmark_page, update_last_page, upsert_document
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 43)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
    doc_id = upsert_document("/tmp/cours.pdf", "cours.pdf", 40, "pdfium_scroll", False)
    update_last_page(doc_id, 12)

    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 44)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)  # rejouée : aucune erreur, rien ne change
    assert _schema_version(conn) == 44
    doc = get_document(doc_id)
    assert (doc["last_page"], doc["bookmark_page"]) == (12, None)

    assert set_bookmark_page(doc_id, 30) is True
    assert get_document(doc_id)["bookmark_page"] == 30
    assert set_bookmark_page(999, 3) is False


def test_v45_labels_the_highlights_by_their_old_color(fresh_db, monkeypatch):
    """Une base v44 avec un utilisateur et des surlignages « key », « explain »,
    « reference » (et une couleur inconnue, que l'ancien code ramenait à
    « key ») : les étiquettes prédéfinies sont semées, chaque surlignage reçoit
    celle de sa couleur, le style « highlight », pas de note, et `updated_at`
    = `created_at`. Rejouable. Les notes suivent la suppression du document ;
    supprimer une étiquette laisse ses surlignages, sans étiquette."""
    from config.settings import ANNOTATION_PRESETS
    from db import get_connection, migrations
    from db.documents import delete_document, upsert_document
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 44)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
    doc_id = upsert_document("/tmp/cours.pdf", "cours.pdf", 40, "pdfium_scroll", False)
    with conn:
        for color, quote in (("key", "clé"), ("explain", "explication"), ("reference", "référence"), ("odd", "?")):
            conn.execute(
                """INSERT INTO reader_highlights (user_id, document_id, page, quote, rects_json, color, created_at)
                   VALUES (1, ?, 2, ?, '[]', ?, '2026-01-02 03:04:05')""",
                (doc_id, quote, color),
            )

    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 45)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)  # rejouée : aucune erreur, rien ne change
    assert _schema_version(conn) == 45

    labels = conn.execute("SELECT id, preset, name, color FROM annotation_labels ORDER BY position").fetchall()
    assert [(row["preset"], row["color"]) for row in labels] == list(ANNOTATION_PRESETS)
    assert all(row["name"] is None for row in labels)
    preset_of = {row["id"]: row["preset"] for row in labels}
    rows = conn.execute(
        "SELECT quote, label_id, style, note, updated_at FROM reader_highlights ORDER BY id"
    ).fetchall()
    assert [(row["quote"], preset_of[row["label_id"]]) for row in rows] == [
        ("clé", "important"), ("explication", "definition"), ("référence", "example"), ("?", "important"),
    ]
    assert {(row["style"], row["note"], row["updated_at"]) for row in rows} == {
        ("highlight", None, "2026-01-02 03:04:05")
    }

    with conn:
        conn.execute(
            "INSERT INTO reader_notes (user_id, document_id, page, kind, body, label_id) VALUES (1, ?, 3, 'signet', '', ?)",
            (doc_id, labels[0]["id"]),
        )
        conn.execute("DELETE FROM annotation_labels WHERE id=?", (labels[1]["id"],))
    assert conn.execute("SELECT label_id FROM reader_highlights WHERE quote='explication'").fetchone()[0] is None
    delete_document(doc_id)
    assert conn.execute("SELECT COUNT(*) FROM reader_notes").fetchone()[0] == 0


def test_v46_keeps_open_sessions_open_and_closed_ones_finalized(fresh_db, monkeypatch):
    """Une base v45 avec une lecture close et une restée ouverte (logiciel
    fermé en pleine lecture) : la migration ajoute `analysis` et `finalized_at`.
    La séance close est réputée finalisée — la reprise au démarrage ne rejoue
    pas l'historique ; l'ouverte reste ouverte, à clore au démarrage. Rejouable."""
    from db import get_connection, migrations
    from db.documents import upsert_document
    from db.schema import SCHEMA_SQL, ensure_default_user
    from db.sessions import end_session, get_session, start_session

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 45)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
    doc_id = upsert_document("/tmp/cours.pdf", "cours.pdf", 40, "pdfium_scroll", False)
    closed = start_session(doc_id)
    end_session(closed, duration_s=600)
    left_open = start_session(doc_id)

    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 46)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)  # rejouée : aucune erreur, rien ne change
    assert _schema_version(conn) == 46
    done, pending = get_session(closed), get_session(left_open)
    assert done["finalized_at"] == done["ended_at"] and done["analysis"] is None
    assert pending["ended_at"] is None and pending["finalized_at"] is None


def test_v47_adds_flashcard_checks_and_keeps_the_cards(fresh_db, monkeypatch):
    """Une base v46 avec des cartes : la migration ajoute `flashcard_checks`
    sans toucher aux cartes. Une relecture suit sa carte : la supprimer
    l'emporte. Rejouable."""
    from db import get_connection, migrations
    from db.flashcard_checks import get_check, save_check
    from db.flashcards import delete_flashcard, get_flashcard, save_flashcard
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 46)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
    card = save_flashcard(1, None, "Que vaut P(B) ?", "La probabilité totale de l'indice.", source="manual")

    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 47)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)  # rejouée : aucune erreur, rien ne change
    assert _schema_version(conn) == 47
    kept = get_flashcard(card)
    assert kept["front"] == "Que vaut P(B) ?"

    save_check(card, kept["dedup_key"], "ok")
    assert get_check(card)["status"] == "ok"
    delete_flashcard(card)
    assert get_check(card) is None


def test_v48_gives_cards_a_source_passage_and_keeps_them(fresh_db, monkeypatch):
    """Une base v47 avec des cartes : la migration ajoute `source_page` et
    `source_quote` à `flashcards`, NULL pour les cartes existantes, qu'elle ne
    réécrit pas. Une carte peut ensuite garder son passage. Rejouable."""
    from db import get_connection, migrations
    from db.flashcards import get_flashcard, save_flashcard
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 47)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
    old_card = save_flashcard(1, None, "Que vaut P(B) ?", "La probabilité totale.", source="manual")
    assert "source_quote" not in {r["name"] for r in conn.execute("PRAGMA table_info(flashcards)")}

    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 48)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)  # rejouée : aucune erreur, rien ne change
    assert _schema_version(conn) == 48
    kept = get_flashcard(old_card)
    assert kept["front"] == "Que vaut P(B) ?"
    assert kept["source_page"] is None and kept["source_quote"] is None
    with conn:
        conn.execute(
            "UPDATE flashcards SET source_page = 3, source_quote = 'La loi des probabilités totales…' WHERE id = ?",
            (old_card,),
        )
    assert get_flashcard(old_card)["source_page"] == 3


def test_v49_gives_reading_sessions_a_mode_and_a_log(fresh_db, monkeypatch):
    """Une base v48 avec une séance de lecture : la migration lui donne le mode
    'etude' (celui d'avant les modes) et crée le journal des changements, qui
    part avec sa séance. Rejouable."""
    from db import get_connection, migrations
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 48)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
        conn.execute("INSERT INTO documents (path, filename, page_count) VALUES ('/tmp/a.pdf', 'a.pdf', 1)")
        session = conn.execute("INSERT INTO reading_sessions (document_id) VALUES (1)").lastrowid

    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 49)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)  # rejouée : aucune erreur, rien ne change
    assert _schema_version(conn) == 49
    assert conn.execute("SELECT mode FROM reading_sessions WHERE id=?", (session,)).fetchone()["mode"] == "etude"
    with conn:
        conn.execute("INSERT INTO reading_mode_changes (session_id, mode) VALUES (?, 'lecture')", (session,))
        conn.execute("DELETE FROM reading_sessions WHERE id=?", (session,))
    assert conn.execute("SELECT COUNT(*) FROM reading_mode_changes").fetchone()[0] == 0


def test_v50_adds_the_intensive_tables_that_follow_their_document(fresh_db, monkeypatch):
    """Une base v49 : la migration crée le cache des unités, la progression
    Intensif et la page de départ ; la progression part avec son document.
    Rejouable."""
    from db import get_connection, migrations
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 49)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
        doc = conn.execute("INSERT INTO documents (path, filename, page_count) VALUES ('/tmp/i.pdf', 'i.pdf', 3)").lastrowid
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 50)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)  # rejouée : aucune erreur, rien ne change
    assert _schema_version(conn) == 50
    with conn:
        conn.execute(
            "INSERT INTO intensive_progress (document_id, page, rank, status, page_hash) VALUES (?, 1, 1, 'valid', 'h')",
            (doc,),
        )
        conn.execute("INSERT INTO intensive_documents (document_id, start_page) VALUES (?, 2)", (doc,))
        conn.execute("INSERT INTO reading_units (content_hash, page, version, units_json) VALUES ('c', 1, 1, '[]')")
        conn.execute("DELETE FROM documents WHERE id=?", (doc,))
    assert conn.execute("SELECT COUNT(*) FROM intensive_progress").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM intensive_documents").fetchone()[0] == 0


def test_v51_turns_corrected_writings_into_exercises(fresh_db, monkeypatch):
    """Une base v50 : la migration crée les erreurs-exercices et les questions
    de langue du quiz, et reprend les erreurs des expressions écrites déjà
    corrigées — bornées comme les nouvelles ; une correction illisible ou une
    erreur inutilisable est passée. Rejouée, rien ne double. Les deux tables
    partent avec leur profil de langue."""
    import json

    from db import get_connection, migrations
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 50)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
        profile = conn.execute("INSERT INTO lang_profiles (user_id, language) VALUES (1, 'espagnol')").lastrowid
        feedback = {"verdict": "partial", "corrected": "Yo estoy contento.", "errors": [
            {"original": "es", "correction": "está", "error_type": "conjugaison", "explanation": "Un état."},
            {"original": "x" * 500, "correction": "y", "error_type": "orthographe", "explanation": ""},
            {"original": "Yo", "correction": "Yo", "error_type": "genre", "explanation": ""},
            "pas un objet",
        ]}
        for text, status, raw in (
            ("Hola. Yo es contento.", "ready", json.dumps(feedback)),
            ("Otra.", "ready", "{illisible"),
            ("Pendiente.", "pending", json.dumps(feedback)),
        ):
            conn.execute(
                "INSERT INTO lang_writings (profile_id, task_json, text, status, feedback_json) VALUES (?, '{}', ?, ?, ?)",
                (profile, text, status, raw),
            )
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 51)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)  # rejouée : rien ne double
    assert _schema_version(conn) == 51
    rows = [dict(r) for r in conn.execute("SELECT * FROM lang_error_items")]
    assert len(rows) == 1
    row = rows[0]
    assert (row["original"], row["correction"], row["sentence"], row["source"], row["occurrences"]) == (
        "es", "está", "Yo es contento.", "writing", 1)
    with conn:
        conn.execute(
            """INSERT INTO lang_quiz_items (profile_id, language, source_ref, kind, question_type, question, answer)
               VALUES (?, 'espagnol', 'error:1', 'error_detection', 'qcm', 'Q ?', 'está')""",
            (profile,),
        )
        conn.execute("DELETE FROM lang_profiles WHERE id=?", (profile,))
    assert conn.execute("SELECT COUNT(*) FROM lang_error_items").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM lang_quiz_items").fetchone()[0] == 0


def test_v52_adds_the_daily_reunions_that_follow_their_profile(fresh_db, monkeypatch):
    """Une base v51 : la migration crée les défis « Retrouvailles », un seul par
    jour et par langue d'un profil, à l'état borné ; ils partent avec leur profil
    de langue. Rejouable."""
    import sqlite3

    from db import get_connection, migrations
    from db.schema import SCHEMA_SQL, ensure_default_user

    conn = get_connection()
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 51)
    with conn:
        conn.executescript(SCHEMA_SQL)
        migrations.run_migrations(conn)
        ensure_default_user(conn)
        profile = conn.execute("INSERT INTO lang_profiles (user_id, language) VALUES (1, 'espagnol')").lastrowid
    monkeypatch.setattr(migrations, "TARGET_SCHEMA_VERSION", 52)
    with conn:
        migrations.run_migrations(conn)
        migrations.run_migrations(conn)  # rejouée : aucune erreur, rien ne change
    assert _schema_version(conn) == 52
    insert = "INSERT INTO lang_reunions (profile_id, language, day, words_json) VALUES (?, 'espagnol', ?, '[]')"
    with conn:
        conn.execute(insert, (profile, "2026-12-10"))
    with pytest.raises(sqlite3.IntegrityError):
        with conn:
            conn.execute(insert, (profile, "2026-12-10"))  # un seul défi par jour
    with pytest.raises(sqlite3.IntegrityError):
        with conn:
            conn.execute("UPDATE lang_reunions SET status='gagné' WHERE profile_id=?", (profile,))
    row = conn.execute("SELECT status, progress_json, finished_at FROM lang_reunions").fetchone()
    assert (row["status"], row["progress_json"], row["finished_at"]) == ("playing", "[]", None)
    with conn:
        conn.execute("DELETE FROM lang_profiles WHERE id=?", (profile,))
    assert conn.execute("SELECT COUNT(*) FROM lang_reunions").fetchone()[0] == 0
