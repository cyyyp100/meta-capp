# db/migrations.py — Migrations SQLite idempotentes
from __future__ import annotations

import logging

from config.settings import DB_SCHEMA_VERSION
from db.version import DatabaseTooNew

logger = logging.getLogger("DB.migrations")


TARGET_SCHEMA_VERSION = DB_SCHEMA_VERSION


def run_migrations(conn) -> None:
    """Applique les migrations nécessaires jusqu'à la version cible.

    Ne sait que monter : une base plus récente que l'application est refusée
    avant toute écriture (B1). `db.get_connection` et `initialize_schema` l'ont
    normalement déjà refusée ; ceci tient si un appelant passe à côté."""
    current = _current_version(conn)
    if current > TARGET_SCHEMA_VERSION:
        raise DatabaseTooNew(current, TARGET_SCHEMA_VERSION)
    if current < 2 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v2(conn)
        _set_version(conn, 2)
        current = 2

    if current < 3 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v3(conn)
        _set_version(conn, 3)
        current = 3

    if current < 4 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v4(conn)
        _set_version(conn, 4)
        current = 4

    if current < 5 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v5(conn)
        _set_version(conn, 5)
        current = 5

    if current < 6 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v6(conn)
        _set_version(conn, 6)
        current = 6

    if current < 7 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v7(conn)
        _set_version(conn, 7)
        current = 7

    if current < 8 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v8(conn)
        _set_version(conn, 8)
        current = 8

    if current < 9 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v9(conn)
        _set_version(conn, 9)
        current = 9

    if current < 10 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v10(conn)
        _set_version(conn, 10)
        current = 10

    if current < 11 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v11(conn)
        _set_version(conn, 11)
        current = 11

    if current < 12 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v12(conn)
        _set_version(conn, 12)
        current = 12

    if current < 13 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v13(conn)
        _set_version(conn, 13)
        current = 13

    if current < 14 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v14(conn)
        _set_version(conn, 14)
        current = 14

    if current < 15 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v15(conn)
        _set_version(conn, 15)
        current = 15

    if current < 16 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v16(conn)
        _set_version(conn, 16)
        current = 16

    if current < 17 <= TARGET_SCHEMA_VERSION:
        # v17 est réservé : la branche `refonte` a posé ce numéro avec un autre
        # contenu sur les bases existantes. Aucune action ici.
        _set_version(conn, 17)
        current = 17

    if current < 18 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v18(conn)
        _set_version(conn, 18)
        current = 18

    if current < 19 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v19(conn)
        _set_version(conn, 19)
        current = 19

    if current < 20 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v20(conn)
        _set_version(conn, 20)
        current = 20

    if current < 21 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v21(conn)
        _set_version(conn, 21)
        current = 21

    if current < 22 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v22(conn)
        _set_version(conn, 22)
        current = 22

    if current < 23 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v23(conn)
        _set_version(conn, 23)
        current = 23

    if current < 24 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v24(conn)
        _set_version(conn, 24)
        current = 24

    if current < 25 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v25(conn)
        _set_version(conn, 25)
        current = 25

    if current < 26 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v26(conn)
        _set_version(conn, 26)
        current = 26

    if current < 27 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v27(conn)
        _set_version(conn, 27)
        current = 27

    if current < 28 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v28(conn)
        _set_version(conn, 28)
        current = 28

    if current < 29 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v29(conn)
        _set_version(conn, 29)
        current = 29

    if current < 30 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v30(conn)
        _set_version(conn, 30)
        current = 30

    if current < 31 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v31(conn)
        _set_version(conn, 31)
        current = 31

    if current < 32 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v32(conn)
        _set_version(conn, 32)
        current = 32

    if current < 33 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v33(conn)
        _set_version(conn, 33)
        current = 33

    if current < 34 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v34(conn)
        _set_version(conn, 34)
        current = 34

    if current < 35 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v35(conn)
        _set_version(conn, 35)
        current = 35

    if current < 36 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v36(conn)
        _set_version(conn, 36)
        current = 36

    if current < 37 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v37(conn)
        _set_version(conn, 37)
        current = 37

    if current < 38 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v38(conn)
        _set_version(conn, 38)
        current = 38

    if current < 39 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v39(conn)
        _set_version(conn, 39)
        current = 39

    if current < 40 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v40(conn)
        _set_version(conn, 40)
        current = 40

    if current < 41 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v41(conn)
        _set_version(conn, 41)
        current = 41

    if current < 42 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v42(conn)
        _set_version(conn, 42)
        current = 42

    if current < 43 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v43(conn)
        _set_version(conn, 43)
        current = 43

    if current < 44 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v44(conn)
        _set_version(conn, 44)
        current = 44

    if current < 45 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v45(conn)
        _set_version(conn, 45)
        current = 45

    if current < 46 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v46(conn)
        _set_version(conn, 46)
        current = 46

    if current < 47 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v47(conn)
        _set_version(conn, 47)
        current = 47

    if current < 48 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v48(conn)
        _set_version(conn, 48)
        current = 48

    if current < 49 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v49(conn)
        _set_version(conn, 49)
        current = 49

    if current < 50 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v50(conn)
        _set_version(conn, 50)
        current = 50

    if current < 51 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v51(conn)
        _set_version(conn, 51)
        current = 51

    if current < 52 <= TARGET_SCHEMA_VERSION:
        _migrate_to_v52(conn)
        _set_version(conn, 52)
        current = 52

    if current < TARGET_SCHEMA_VERSION:
        _set_version(conn, TARGET_SCHEMA_VERSION)


def _current_version(conn) -> int:
    row = conn.execute(
        "SELECT version FROM schema_version ORDER BY version DESC LIMIT 1"
    ).fetchone()
    return int(row["version"]) if row else 1


def _set_version(conn, version: int) -> None:
    conn.execute("DELETE FROM schema_version")
    conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
    logger.info("Version schéma SQLite : v%s", version)


def _migrate_to_v2(conn) -> None:
    logger.info("Migration SQLite v2 démarrée")

    _ensure_column(conn, "documents", "doc_type", "TEXT DEFAULT 'book'")
    _ensure_column(conn, "questions", "llm_model", "TEXT")
    _ensure_column(conn, "reading_sessions", "user_id", "INTEGER DEFAULT 1")
    _ensure_column(conn, "reading_sessions", "duration_s", "INTEGER")
    _ensure_column(conn, "reading_sessions", "chapters_completed", "TEXT")

    _ensure_v2_tables(conn)
    logger.info("Migration SQLite v2 terminée")


def _ensure_column(conn, table: str, column: str, definition: str) -> None:
    columns = {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        logger.info("Colonne SQLite ajoutée : %s.%s", table, column)


def _migrate_to_v3(conn) -> None:
    logger.info("Migration SQLite v3 démarrée")
    _ensure_column(conn, "questions", "session_id", "INTEGER")
    _ensure_column(conn, "questions", "chapter_id", "INTEGER")
    _ensure_column(conn, "questions", "question_type", "TEXT")
    _ensure_column(conn, "questions", "choices_json", "TEXT")
    logger.info("Migration SQLite v3 terminée")


def _migrate_to_v4(conn) -> None:
    logger.info("Migration SQLite v4 démarrée")
    renames = (
        ("text_comprehension", "context_comprehension"),
        ("space_vision", "retention"),
        ("math", "curiosity"),
    )
    for old, new in renames:
        _rename_column_if_exists(conn, "metacog_profile", old, new)

    _ensure_column(conn, "metacog_profile", "context_comprehension", "REAL DEFAULT 50.0")
    _ensure_column(conn, "metacog_profile", "retention", "REAL DEFAULT 50.0")
    _ensure_column(conn, "metacog_profile", "curiosity", "REAL DEFAULT 50.0")
    _rename_criterion_values(conn, "metacog_history", "criterion", renames)
    _rename_criterion_values(conn, "session_gauges", "gauge_name", renames)
    logger.info("Migration SQLite v4 terminée")


def _migrate_to_v5(conn) -> None:
    logger.info("Migration SQLite v5 démarrée")
    _ensure_column(conn, "metacog_profile", "meta_cognition", "REAL DEFAULT 50.0")
    logger.info("Migration SQLite v5 terminée")


def _migrate_to_v6(conn) -> None:
    logger.info("Migration SQLite v6 démarrée")
    _ensure_column(conn, "flashcards", "assets_json", "TEXT")
    logger.info("Migration SQLite v6 terminée")


def _migrate_to_v7(conn) -> None:
    logger.info("Migration SQLite v7 démarrée")
    _ensure_column(conn, "user", "speed_ms", "INTEGER DEFAULT 500")
    logger.info("Migration SQLite v7 terminée")


def _migrate_to_v8(conn) -> None:
    logger.info("Migration SQLite v8 démarrée")
    _ensure_column(conn, "documents", "subject", "TEXT")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS subject_profile (
            user_id         INTEGER NOT NULL REFERENCES user(id) ON DELETE CASCADE,
            subject         TEXT NOT NULL,
            level           REAL DEFAULT 50.0,
            questions_count INTEGER DEFAULT 0,
            correct_count   INTEGER DEFAULT 0,
            updated_at      DATETIME DEFAULT (datetime('now')),
            PRIMARY KEY (user_id, subject)
        );
        CREATE INDEX IF NOT EXISTS idx_subject_profile_user ON subject_profile(user_id);
        """
    )
    logger.info("Migration SQLite v8 terminée")


def _migrate_to_v9(conn) -> None:
    logger.info("Migration SQLite v9 démarrée")
    _ensure_subject_history_table(conn)
    logger.info("Migration SQLite v9 terminée")


def _rename_column_if_exists(conn, table: str, old: str, new: str) -> None:
    columns = _table_columns(conn, table)
    if old not in columns:
        return
    if new in columns:
        logger.warning("Renommage ignoré : %s.%s et %s.%s existent déjà", table, old, table, new)
        return
    conn.execute(f"ALTER TABLE {table} RENAME COLUMN {old} TO {new}")
    logger.info("Colonne SQLite renommée : %s.%s -> %s", table, old, new)


def _rename_criterion_values(conn, table: str, column: str, renames: tuple[tuple[str, str], ...]) -> None:
    columns = _table_columns(conn, table)
    if column not in columns:
        return
    for old, new in renames:
        conn.execute(f"UPDATE {table} SET {column}=? WHERE {column}=?", (new, old))


def _table_columns(conn, table: str) -> set[str]:
    return {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }


def _ensure_v2_tables(conn) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS user (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT NOT NULL,
            speed_ms    INTEGER DEFAULT 500,
            created_at  DATETIME DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS answers (
            id                 INTEGER PRIMARY KEY AUTOINCREMENT,
            question_id        INTEGER REFERENCES questions(id) ON DELETE CASCADE,
            user_id            INTEGER NOT NULL REFERENCES user(id) ON DELETE CASCADE,
            session_id         INTEGER REFERENCES reading_sessions(id) ON DELETE SET NULL,
            answer_text        TEXT NOT NULL,
            verdict            TEXT,
            feedback           TEXT,
            completion         TEXT,
            hint               TEXT,
            response_time_ms   INTEGER,
            length_chars       INTEGER,
            length_words       INTEGER,
            metacog_signals    TEXT,
            attempt_number     INTEGER DEFAULT 1,
            answered_at        DATETIME DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS session_gauges (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id  INTEGER NOT NULL REFERENCES reading_sessions(id) ON DELETE CASCADE,
            t           REAL NOT NULL,
            gauge_name  TEXT NOT NULL,
            value       REAL NOT NULL
        );

        CREATE TABLE IF NOT EXISTS metacog_profile (
            user_id             INTEGER PRIMARY KEY REFERENCES user(id) ON DELETE CASCADE,
            context_comprehension REAL DEFAULT 50.0,
            creativity          REAL DEFAULT 50.0,
            retention           REAL DEFAULT 50.0,
            curiosity           REAL DEFAULT 50.0,
            meta_cognition      REAL DEFAULT 50.0,
            attention           REAL DEFAULT 50.0,
            sessions_count      INTEGER DEFAULT 0,
            updated_at          DATETIME DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS metacog_history (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id        INTEGER NOT NULL REFERENCES user(id) ON DELETE CASCADE,
            session_id     INTEGER REFERENCES reading_sessions(id) ON DELETE SET NULL,
            criterion      TEXT NOT NULL,
            value_before   REAL NOT NULL,
            value_after    REAL NOT NULL,
            session_score  REAL NOT NULL,
            alpha          REAL NOT NULL,
            recorded_at    DATETIME DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS flashcards (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id        INTEGER NOT NULL REFERENCES user(id) ON DELETE CASCADE,
            question_id    INTEGER REFERENCES questions(id) ON DELETE SET NULL,
            document_id    INTEGER REFERENCES documents(id) ON DELETE SET NULL,
            chapter_id     INTEGER REFERENCES chapters(id) ON DELETE SET NULL,
            front          TEXT NOT NULL,
            back           TEXT NOT NULL,
            tags           TEXT,
            assets_json    TEXT,
            difficulty     INTEGER DEFAULT 2,
            source         TEXT DEFAULT 'auto',
            last_reviewed  DATETIME,
            review_count   INTEGER DEFAULT 0,
            last_verdict   TEXT,
            created_at     DATETIME DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS rephrasing (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            question_id       INTEGER REFERENCES questions(id) ON DELETE SET NULL,
            session_id        INTEGER REFERENCES reading_sessions(id) ON DELETE SET NULL,
            angle             TEXT,
            rephrased_text    TEXT NOT NULL,
            note              TEXT,
            created_at        DATETIME DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS session_reflections (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id      INTEGER REFERENCES reading_sessions(id) ON DELETE CASCADE,
            user_id         INTEGER NOT NULL REFERENCES user(id) ON DELETE CASCADE,
            question_text   TEXT NOT NULL,
            answer_text     TEXT NOT NULL,
            question_order  INTEGER DEFAULT 0,
            created_at      DATETIME DEFAULT (datetime('now'))
        );

        CREATE INDEX IF NOT EXISTS idx_answers_session ON answers(session_id);
        CREATE INDEX IF NOT EXISTS idx_answers_question ON answers(question_id);
        CREATE INDEX IF NOT EXISTS idx_session_gauges_session ON session_gauges(session_id);
        CREATE INDEX IF NOT EXISTS idx_flashcards_user ON flashcards(user_id);
        CREATE INDEX IF NOT EXISTS idx_metacog_history_user ON metacog_history(user_id);
        CREATE INDEX IF NOT EXISTS idx_session_reflections_session ON session_reflections(session_id);
        """
    )


def _migrate_to_v10(conn) -> None:
    logger.info("Migration SQLite v10 démarrée")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS login_streak (
            user_id    INTEGER PRIMARY KEY REFERENCES user(id) ON DELETE CASCADE,
            streak     INTEGER DEFAULT 1,
            last_login TEXT NOT NULL
        );
        """
    )
    logger.info("Migration SQLite v10 terminée")


def _migrate_to_v11(conn) -> None:
    logger.info("Migration SQLite v11 démarrée")
    _ensure_column(conn, "questions", "source_context", "TEXT")
    logger.info("Migration SQLite v11 terminée")


def _migrate_to_v12(conn) -> None:
    logger.info("Migration SQLite v12 démarrée")
    _ensure_column(conn, "questions", "source_block_id", "TEXT")
    logger.info("Migration SQLite v12 terminée")


def _migrate_to_v13(conn) -> None:
    logger.info("Migration SQLite v13 démarrée")
    _ensure_column(conn, "pages_cache", "enrich_assets", "INTEGER DEFAULT 1")
    _ensure_column(conn, "pages_cache", "page_plan_json", "TEXT")
    _ensure_column(conn, "pages_cache", "layout_risk_json", "TEXT")
    _ensure_column(conn, "pages_cache", "quality_score", "REAL")
    _ensure_column(conn, "pages_cache", "warnings_json", "TEXT")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS document_index (
            doc_id                   INTEGER PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
            pdf_hash                 TEXT NOT NULL,
            opendataloader_status    TEXT NOT NULL DEFAULT 'pending',
            detected_document_type   TEXT,
            chapters_json            TEXT,
            global_assets_json       TEXT,
            backend_report_json      TEXT,
            created_at               DATETIME DEFAULT (datetime('now')),
            updated_at               DATETIME DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS llm_pdf_cache (
            cache_key    TEXT NOT NULL,
            task_type    TEXT NOT NULL,
            input_hash   TEXT NOT NULL,
            output_json  TEXT NOT NULL,
            confidence   REAL,
            model        TEXT,
            created_at   DATETIME DEFAULT (datetime('now')),
            PRIMARY KEY (cache_key, task_type)
        );

        CREATE TABLE IF NOT EXISTS asset_cache (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id       INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            page_number  INTEGER NOT NULL,
            block_id     TEXT,
            asset_type   TEXT NOT NULL,
            image_path   TEXT NOT NULL,
            bbox         TEXT,
            source       TEXT,
            confidence   REAL,
            created_at   DATETIME DEFAULT (datetime('now'))
        );

        CREATE INDEX IF NOT EXISTS idx_document_index_hash ON document_index(pdf_hash);
        CREATE INDEX IF NOT EXISTS idx_llm_pdf_cache_task ON llm_pdf_cache(task_type);
        CREATE INDEX IF NOT EXISTS idx_asset_cache_doc_page ON asset_cache(doc_id, page_number);
        """
    )
    logger.info("Migration SQLite v13 terminée")


def _migrate_to_v14(conn) -> None:
    logger.info("Migration SQLite v14 démarrée")
    _ensure_column(conn, "user", "lang", "TEXT NOT NULL DEFAULT 'fr'")
    logger.info("Migration SQLite v14 terminée")


def _migrate_to_v15(conn) -> None:
    logger.info("Migration SQLite v15 démarrée")
    _ensure_column(conn, "flashcards", "session_id", "INTEGER REFERENCES reading_sessions(id) ON DELETE SET NULL")
    logger.info("Migration SQLite v15 terminée")


def _migrate_to_v16(conn) -> None:
    logger.info("Migration SQLite v16 démarrée")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS lang_profiles (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id        INTEGER NOT NULL REFERENCES user(id) ON DELETE CASCADE,
            language       TEXT NOT NULL,
            current_lesson INTEGER DEFAULT 1,
            phase          TEXT DEFAULT 'passive',
            created_at     DATETIME DEFAULT (datetime('now')),
            last_session   DATETIME,
            UNIQUE(user_id, language)
        );

        CREATE TABLE IF NOT EXISTS lang_curriculum (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            language       TEXT NOT NULL,
            lesson_n       INTEGER NOT NULL,
            theme          TEXT NOT NULL,
            grammar_point  TEXT,
            vocabulary_json TEXT,
            level          TEXT DEFAULT 'A1',
            reuses_json    TEXT,
            generated_at   DATETIME DEFAULT (datetime('now')),
            UNIQUE(language, lesson_n)
        );

        CREATE TABLE IF NOT EXISTS lang_lesson_cache (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_id      INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
            lesson_n        INTEGER NOT NULL,
            dialogue_json   TEXT,
            notes_json      TEXT,
            vocabulary_json TEXT,
            generated_at    DATETIME DEFAULT (datetime('now')),
            UNIQUE(profile_id, lesson_n)
        );

        CREATE TABLE IF NOT EXISTS lang_sessions (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_id  INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
            lesson_n    INTEGER NOT NULL,
            date        DATETIME DEFAULT (datetime('now')),
            duration_s  INTEGER,
            score       REAL
        );

        CREATE TABLE IF NOT EXISTS lang_errors (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_id  INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
            lesson_n    INTEGER NOT NULL,
            error_type  TEXT,
            word        TEXT,
            context     TEXT,
            count       INTEGER DEFAULT 1,
            last_seen   DATETIME DEFAULT (datetime('now')),
            UNIQUE(profile_id, word, error_type)
        );

        CREATE TABLE IF NOT EXISTS lang_exercises_cache (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_id     INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
            lesson_n       INTEGER NOT NULL,
            exercise_type  TEXT NOT NULL,
            content_json   TEXT,
            generated_at   DATETIME DEFAULT (datetime('now')),
            UNIQUE(profile_id, lesson_n, exercise_type)
        );

        CREATE INDEX IF NOT EXISTS idx_lang_profiles_user    ON lang_profiles(user_id);
        CREATE INDEX IF NOT EXISTS idx_lang_curriculum_lang  ON lang_curriculum(language);
        CREATE INDEX IF NOT EXISTS idx_lang_lesson_profile   ON lang_lesson_cache(profile_id);
        CREATE INDEX IF NOT EXISTS idx_lang_sessions_profile ON lang_sessions(profile_id);
        CREATE INDEX IF NOT EXISTS idx_lang_errors_profile   ON lang_errors(profile_id);
        CREATE INDEX IF NOT EXISTS idx_lang_exercises_profile ON lang_exercises_cache(profile_id);
    """)
    logger.info("Migration SQLite v16 terminée")


def _migrate_to_v18(conn) -> None:
    """Lecteur scroll libre + bulle assistant : préférences utilisateur et index.

    Idempotente : certaines bases v17 viennent d'une autre branche.
    """
    logger.info("Migration SQLite v18 démarrée")
    _ensure_column(conn, "user", "assistant_mode", "TEXT NOT NULL DEFAULT 'normal'")
    _ensure_column(conn, "user", "bubble_rel_x", "REAL")
    _ensure_column(conn, "user", "bubble_rel_y", "REAL")
    conn.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_questions_session ON questions(session_id);
        CREATE INDEX IF NOT EXISTS idx_questions_scope ON questions(scope_type);
        """
    )
    logger.info("Migration SQLite v18 terminée")


def _migrate_to_v19(conn) -> None:
    """Répétition espacée des flashcards + persistance du dwell par page."""
    logger.info("Migration SQLite v19 démarrée")
    _ensure_column(conn, "flashcards", "due_at", "DATETIME")
    _ensure_column(conn, "flashcards", "interval_days", "REAL DEFAULT 1.0")
    # Cartes existantes : dues immédiatement pour amorcer le cycle de révision.
    # Heure locale pour rester comparable aux échéances écrites par db.flashcards.
    conn.execute("UPDATE flashcards SET due_at = datetime('now', 'localtime') WHERE due_at IS NULL")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS page_dwell (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id  INTEGER NOT NULL REFERENCES reading_sessions(id) ON DELETE CASCADE,
            page        INTEGER NOT NULL,
            dwell_s     REAL DEFAULT 0.0,
            visits      INTEGER DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_page_dwell_session ON page_dwell(session_id);
        CREATE INDEX IF NOT EXISTS idx_flashcards_due ON flashcards(user_id, due_at);
        """
    )
    logger.info("Migration SQLite v19 terminée")


def _migrate_to_v20(conn) -> None:
    """Surlignages persistants du lecteur web (mémorisés entre sessions).

    Le texte surligné par l'étudiant est conservé en base : il réapparaît à la
    réouverture du PDF et enrichit le contexte transmis au LLM.
    """
    logger.info("Migration SQLite v20 démarrée")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS reader_highlights (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id      INTEGER NOT NULL REFERENCES user(id) ON DELETE CASCADE,
            document_id  INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            page         INTEGER NOT NULL,
            quote        TEXT NOT NULL,
            rects_json   TEXT NOT NULL,
            color        TEXT DEFAULT 'key',
            created_at   DATETIME DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_reader_highlights_doc ON reader_highlights(document_id);
        CREATE INDEX IF NOT EXISTS idx_reader_highlights_user_doc ON reader_highlights(user_id, document_id);
        """
    )
    logger.info("Migration SQLite v20 terminée")


def _migrate_to_v21(conn) -> None:
    """v21 : analyse générale de l'apprenant (texte rédigé par le LLM en fin de
    session) stockée sur le profil métacognitif et affichée sur la page profil."""
    logger.info("Migration SQLite v21 démarrée")
    _ensure_column(conn, "metacog_profile", "general_analysis", "TEXT")
    _ensure_column(conn, "metacog_profile", "general_analysis_updated_at", "DATETIME")
    logger.info("Migration SQLite v21 terminée")


def _migrate_to_v22(conn) -> None:
    """Séquenceur adaptatif de sessions de langue (méthode Assimil).

    Chaque session est désormais décidée et générée juste-à-temps : on mémorise
    le TYPE joué par session (anti-répétition + répartition des compétences), on
    pose le catalogue statique des types (jamais généré par LLM), et on trace les
    décisions du séquenceur. `lang_curriculum` n'est plus alimentée mais reste en
    base (pas de migration destructive). Le catalogue est seedé au démarrage par
    db.lang_db.seed_session_types (source de vérité côté code).
    """
    logger.info("Migration SQLite v22 démarrée")
    _ensure_column(conn, "lang_sessions", "session_type", "TEXT DEFAULT 'dialogue_ecoute'")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS lang_session_types (
            code         TEXT PRIMARY KEY,
            phase        TEXT NOT NULL,
            skill        TEXT NOT NULL,
            label        TEXT NOT NULL,
            description  TEXT,
            render_kind  TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS lang_sequencer_log (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_id  INTEGER REFERENCES lang_profiles(id) ON DELETE CASCADE,
            session_n   INTEGER,
            chosen_type TEXT,
            reason      TEXT,
            created_at  TEXT DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_lang_sequencer_profile ON lang_sequencer_log(profile_id);
        """
    )
    logger.info("Migration SQLite v22 terminée")


def _migrate_to_v23(conn) -> None:
    """Page « Brainstorming » : chat libre avec Clikoda + mémoire par discussion.

    Chaque discussion garde l'historique complet de ses messages (réouvrable tel
    quel) PLUS un résumé glissant (`summary`) utilisé comme aperçu dans la liste
    et comme contexte compacté envoyé au LLM quand l'historique devient long.
    """
    logger.info("Migration SQLite v23 démarrée")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS brainstorm_discussions (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id             INTEGER NOT NULL REFERENCES user(id) ON DELETE CASCADE,
            title               TEXT NOT NULL,
            summary             TEXT DEFAULT '',
            summary_upto_msg_id INTEGER DEFAULT 0,
            message_count       INTEGER DEFAULT 0,
            created_at          DATETIME DEFAULT (datetime('now')),
            updated_at          DATETIME DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS brainstorm_messages (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            discussion_id INTEGER NOT NULL REFERENCES brainstorm_discussions(id) ON DELETE CASCADE,
            role          TEXT NOT NULL,
            content       TEXT NOT NULL,
            sources_json  TEXT,
            created_at    DATETIME DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_bm_discussion ON brainstorm_messages(discussion_id);
        """
    )
    logger.info("Migration SQLite v23 terminée")


def _migrate_to_v24(conn) -> None:
    """Séances de langue façon Assimil (10 exercices, arc 4 temps) + écriture + niveau.

    Une « séance » (`lang_lessons`) regroupe désormais 10 exercices joués en
    séquence sur une page dédiée. Chaque exercice reste tracé dans `lang_sessions`
    (au grain compétence, pour le séquenceur) mais rattaché à sa séance via
    `lesson_id`/`slot_index`/`temps`. Le profil porte un niveau CEFR explicite et un
    drapeau de test de niveau passé. Les flashcards gagnent une colonne `language`
    pour accueillir le vocabulaire auto-généré (recto FR / verso langue cible).
    Les nouveaux types de session (phase `writing`) sont posés par
    db.lang_db.seed_session_types au démarrage (source de vérité côté code).
    """
    logger.info("Migration SQLite v24 démarrée")
    # Séance = 10 exercices, arc 4 temps, thème/dialogue central partagé.
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS lang_lessons (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_id    INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
            lesson_n      INTEGER NOT NULL,
            theme         TEXT DEFAULT '',
            dialogue_json TEXT,
            plan_json     TEXT,
            level         TEXT DEFAULT 'A1',
            status        TEXT DEFAULT 'in_progress',
            score         REAL,
            duration_s    INTEGER,
            created_at    DATETIME DEFAULT (datetime('now')),
            completed_at  DATETIME
        );
        CREATE INDEX IF NOT EXISTS idx_lang_lessons_profile ON lang_lessons(profile_id);
        """
    )
    # lang_sessions devient le record par EXERCICE, rattaché à sa séance.
    _ensure_column(conn, "lang_sessions", "lesson_id", "INTEGER REFERENCES lang_lessons(id) ON DELETE CASCADE")
    _ensure_column(conn, "lang_sessions", "slot_index", "INTEGER")
    _ensure_column(conn, "lang_sessions", "temps", "TEXT")
    # Profil : niveau CEFR explicite + test de niveau passé.
    _ensure_column(conn, "lang_profiles", "level", "TEXT DEFAULT 'A1'")
    _ensure_column(conn, "lang_profiles", "placement_done", "INTEGER DEFAULT 0")
    # Flashcards de vocabulaire de langue (NULL pour les flashcards PDF).
    _ensure_column(conn, "flashcards", "language", "TEXT")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_flashcards_lang ON flashcards(user_id, language)"
    )
    logger.info("Migration SQLite v24 terminée")


def _ensure_subject_history_table(conn) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS subject_history (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id        INTEGER NOT NULL REFERENCES user(id) ON DELETE CASCADE,
            session_id     INTEGER REFERENCES reading_sessions(id) ON DELETE SET NULL,
            subject        TEXT NOT NULL,
            value_before   REAL NOT NULL,
            value_after    REAL NOT NULL,
            source         TEXT DEFAULT 'session',
            recorded_at    DATETIME DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_subject_history_user ON subject_history(user_id);
        CREATE INDEX IF NOT EXISTS idx_subject_history_subject ON subject_history(user_id, subject);
        """
    )


def _migrate_to_v25(conn) -> None:
    """Documents servis en blocs de texte, ancrage texte des surlignages.

    - `reader_highlights.anchor_json` : ancrage TEXTE {block_id, start, end}
      des surlignages sur contenu servi en blocs (les rects points PDF restent
      la référence des documents raster).
    - `documents.content_hash` : sha256 tronqué du fichier — clé des caches.
    - `ocr_pages`, `app_settings` : tables créées ici et laissées vides dans
      cette édition ; conservées pour que la base reste compatible avec les
      bases existantes et rejouable de bout en bout.
    """
    logger.info("Migration SQLite v25 démarrée")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS ocr_pages (
            document_id      INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            page             INTEGER NOT NULL,
            markdown         TEXT NOT NULL DEFAULT '',
            blocks_json      TEXT NOT NULL DEFAULT '[]',
            model            TEXT,
            pipeline_version INTEGER DEFAULT 1,
            created_at       DATETIME DEFAULT (datetime('now')),
            PRIMARY KEY (document_id, page)
        );
        CREATE TABLE IF NOT EXISTS app_settings (
            key   TEXT PRIMARY KEY,
            value TEXT
        );
        """
    )
    _ensure_column(conn, "documents", "ocr_status", "TEXT DEFAULT 'none'")
    _ensure_column(conn, "documents", "ocr_pages_done", "INTEGER DEFAULT 0")
    _ensure_column(conn, "documents", "ocr_error", "TEXT")
    _ensure_column(conn, "documents", "content_hash", "TEXT")
    _ensure_column(conn, "reader_highlights", "anchor_json", "TEXT")
    logger.info("Migration SQLite v25 terminée")


def _migrate_to_v26(conn) -> None:
    """Bibliothèque : dossiers utilisateur (arbre) + fiche LLM des documents.

    - `library_folders` porte l'arbre par auto-référence `parent_id`. SQLite ne
      sait pas exprimer l'acyclicité : le garde-fou est dans `services/folders`,
      la base n'assure que l'intégrité référentielle.
    - Politique de suppression, volontairement asymétrique : `ON DELETE CASCADE`
      sur `parent_id` (supprimer un dossier emporte son sous-arbre de dossiers),
      mais `ON DELETE SET NULL` sur `documents.folder_id` — un document n'est
      JAMAIS supprimé avec son dossier, il redevient « non classé ». C'est la
      seule politique acceptable pour un rangement fait à la souris.
    - `documents.auto_summary` / `keywords` / `digest_status` : sortie de la
      tâche LLM `document_digest` jouée à l'import, qui remplace
      `subject_detection`. `keywords` est un tableau JSON en TEXT, exactement
      comme `flashcards.tags`, et passe par la même normalisation (`utils.tags`).
    - Les documents déjà importés ne sont pas repris : ils restent en
      `digest_status='none'`, sans résumé, et restent trouvables par leur nom.
    """
    logger.info("Migration SQLite v26 démarrée")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS library_folders (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL DEFAULT 1 REFERENCES user(id) ON DELETE CASCADE,
            parent_id  INTEGER REFERENCES library_folders(id) ON DELETE CASCADE,
            name       TEXT NOT NULL,
            position   INTEGER NOT NULL DEFAULT 0,
            created_at DATETIME DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_library_folders_parent
            ON library_folders(user_id, parent_id, position);
        """
    )
    # `ALTER TABLE ... ADD COLUMN` avec clause REFERENCES : SQLite l'accepte tant
    # que la valeur par défaut est NULL — c'est le cas de folder_id.
    _ensure_column(
        conn, "documents", "folder_id",
        "INTEGER REFERENCES library_folders(id) ON DELETE SET NULL",
    )
    _ensure_column(conn, "documents", "auto_summary", "TEXT")
    _ensure_column(conn, "documents", "keywords", "TEXT DEFAULT '[]'")
    _ensure_column(conn, "documents", "digest_status", "TEXT DEFAULT 'none'")
    # Index posé après l'ALTER : la colonne n'existe pas avant.
    conn.executescript(
        "CREATE INDEX IF NOT EXISTS idx_documents_folder ON documents(folder_id);"
    )
    logger.info("Migration SQLite v26 terminée")


def _migrate_to_v27(conn) -> None:
    """Série d'ÉTUDE (et non de connexion) : record + tolérance d'un jour.

    Trois défauts de la v1 corrigés ensemble, parce qu'ils ne sont qu'un :

    - la série s'incrémentait dans un `GET /api/streak` — ouvrir l'app suffisait
      à « étudier ». Elle s'incrémente désormais à la FIN d'une session
      (`services/session.finalize_session`), d'où le renommage de la colonne :
      `last_login` mentait sur ce qu'elle mesure ;
    - aucun record n'était conservé : casser sa série effaçait toute trace de
      l'avoir tenue. `longest_streak` la garde ;
    - un seul jour manqué remettait le compteur à 1. La tolérance d'un jour vit
      dans `db/user.record_study_day`, pas ici — la base ne stocke que la date.

    `RENAME COLUMN` (SQLite ≥ 3.25) sous garde de `PRAGMA table_info` : rejouer
    la migration sur une base déjà migrée ne fait rien."""
    logger.info("Migration SQLite v27 démarrée")
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(login_streak)")}
    if "last_study_day" not in columns and "last_login" in columns:
        with conn:
            conn.execute("ALTER TABLE login_streak RENAME COLUMN last_login TO last_study_day")
    _ensure_column(conn, "login_streak", "longest_streak", "INTEGER DEFAULT 0")
    # Une base existante a déjà une série en cours : elle EST le record connu.
    conn.execute(
        "UPDATE login_streak SET longest_streak=streak "
        "WHERE longest_streak IS NULL OR longest_streak < streak"
    )
    logger.info("Migration SQLite v27 terminée")


def _migrate_to_v28(conn) -> None:
    """Mémoire des questions DÉJÀ SERVIES en quiz (`quiz_exposures`).

    Sans elle, la sélection n'avait aucun moyen de savoir ce qu'elle venait de
    poser : deux sessions d'affilée sur la même matière rendaient exactement les
    mêmes questions, indéfiniment. `answers` ne pouvait pas jouer ce rôle —
    `/api/quiz/answer` ne transporte aucun `question_id`, et les questions du
    catalogue statique n'ont pas de ligne dans `questions`.

    Table neuve : rien à reprendre d'une base existante. L'absence de ligne vaut
    « jamais servie », c'est-à-dire aucun amortissement (`services/selection.cooldown`).
    """
    logger.info("Migration SQLite v28 démarrée")
    with conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS quiz_exposures (
                   user_id        INTEGER NOT NULL REFERENCES user(id) ON DELETE CASCADE,
                   question_id    INTEGER NOT NULL,
                   source         TEXT NOT NULL DEFAULT 'reading',
                   times_served   INTEGER NOT NULL DEFAULT 0,
                   last_served_at DATETIME,
                   PRIMARY KEY (user_id, question_id)
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_quiz_exposures_user "
            "ON quiz_exposures(user_id, last_served_at)"
        )
    logger.info("Migration SQLite v28 terminée")


def _migrate_to_v29(conn) -> None:
    """Doublons de flashcards : une clé, un index UNIQUE, et le ménage.

    Rien n'empêchait d'enregistrer deux fois la même carte : « + Flashcard »
    cliqué deux fois sous la même réponse de Clikoda, une carte auto créée à la
    bonne réponse puis recréée à la main, la même question tapée deux fois.
    Chaque doublon revenait ensuite deux fois dans l'échauffement et faussait
    la répétition espacée (deux échéances pour un seul souvenir).

    `dedup_key` est l'empreinte de la SOURCE de la carte (`utils.text.fingerprint`
    du recto et du verso — ou, pour une carte réécrite par le LLM depuis un
    échange, de l'échange brut : la réécriture n'est pas déterministe, elle ne
    peut pas servir de clé). L'index UNIQUE (utilisateur, clé) est la garantie ;
    `db.flashcards.save_flashcard` s'y appuie (`ON CONFLICT DO NOTHING`).

    Reprise de l'existant : la clé est calculée depuis le recto/verso, et parmi
    les cartes qui partagent une clé on garde celle qui a le plus d'historique
    de révision (puis la plus ancienne) — c'est elle que la répétition espacée
    connaît. Les autres partent, sinon l'index ne pourrait pas être posé."""
    from utils.text import fingerprint

    logger.info("Migration SQLite v29 démarrée")
    _ensure_column(conn, "flashcards", "dedup_key", "TEXT")
    rows = conn.execute(
        """SELECT id, user_id, front, back FROM flashcards
           ORDER BY COALESCE(review_count, 0) DESC, id ASC"""
    ).fetchall()
    kept: set[tuple[int, str]] = set()
    removed = 0
    with conn:
        for row in rows:
            key = fingerprint(row["front"] or "", row["back"] or "")
            slot = (int(row["user_id"]), key)
            if slot in kept:
                conn.execute("DELETE FROM flashcards WHERE id=?", (row["id"],))
                removed += 1
                continue
            kept.add(slot)
            conn.execute("UPDATE flashcards SET dedup_key=? WHERE id=?", (key, row["id"]))
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_flashcards_dedup "
            "ON flashcards(user_id, dedup_key)"
        )
    if removed:
        logger.info("Migration v29 : %s flashcard(s) en doublon supprimée(s)", removed)
    logger.info("Migration SQLite v29 terminée")


def _migrate_to_v30(conn) -> None:
    """Vecteurs d'embedding des passages d'un document (`document_embeddings`).

    La recherche de l'assistant dans le document lu (services/pdf_rag) gagne
    une couche sémantique : chaque passage de l'index est plongé une fois par
    OLLAMA_EMBED_MODEL, et les vecteurs sont conservés ici pour que la
    réouverture d'un document ne repaie pas l'indexation (une à deux minutes
    pour un livre). Une ligne par document, tous les vecteurs en un blob
    float32 ; `mtime`, `chunk_hash` et `model` disent pour quel fichier, quel
    découpage et quel modèle elle vaut — cf. db/embeddings.py.

    Table neuve, rien à reprendre : l'absence de ligne vaut « à calculer »."""
    logger.info("Migration SQLite v30 démarrée")
    with conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS document_embeddings (
                   doc_id      INTEGER PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
                   mtime       REAL NOT NULL,
                   model       TEXT NOT NULL,
                   chunk_hash  TEXT NOT NULL,
                   dim         INTEGER NOT NULL,
                   count       INTEGER NOT NULL,
                   vectors     BLOB NOT NULL,
                   created_at  DATETIME DEFAULT (datetime('now'))
               )"""
        )
    logger.info("Migration SQLite v30 terminée")


def _migrate_to_v31(conn) -> None:
    """Prononciation des flashcards de vocabulaire (`flashcards.pronunciation`).

    Le verso d'une carte de langue est la réponse attendue (traductions de la
    séance, rapprochement SR par `find_lang_flashcard_id`) : la transcription
    phonétique ne peut pas y être collée sans fausser la correction. Colonne à
    part, nullable — une carte existante sans prononciation la reçoit la
    prochaine fois que son mot revient dans un exercice."""
    logger.info("Migration SQLite v31 démarrée")
    with conn:
        _ensure_column(conn, "flashcards", "pronunciation", "TEXT")
    logger.info("Migration SQLite v31 terminée")


def _migrate_to_v32(conn) -> None:
    """Pauses de lecture (`session_pauses`), une ligne par pause prise.

    Pendant une pause, le lecteur fige tout (dérive d'attention, dwell,
    interventions) : il ne reste à mesurer que la pause elle-même — sa durée,
    ce qui l'a déclenchée (bouton de l'élève ou conseil de Clikoda accepté) et la
    dernière recommandation du LLM qui la précédait, avec son délai. Le type et
    le délai sont gardés bruts pour pouvoir réinterpréter plus tard ce qui
    compte comme « après une recommandation » (cf. services/pause.py).

    Table neuve, en cascade sur la session : abandonner ou supprimer une séance
    emporte ses pauses comme son dwell."""
    logger.info("Migration SQLite v32 démarrée")
    with conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS session_pauses (
                   id                      INTEGER PRIMARY KEY AUTOINCREMENT,
                   session_id              INTEGER NOT NULL REFERENCES reading_sessions(id) ON DELETE CASCADE,
                   started_at              TEXT NOT NULL,
                   page                    INTEGER,
                   duration_s              REAL NOT NULL,
                   planned_s               REAL,
                   source                  TEXT NOT NULL,
                   after_recommendation    INTEGER NOT NULL DEFAULT 0,
                   recommendation_kind     TEXT,
                   recommendation_delay_s  REAL,
                   attention_at_start      REAL,
                   ended_by                TEXT NOT NULL
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_session_pauses_session ON session_pauses(session_id)"
        )
    logger.info("Migration SQLite v32 terminée")


def _migrate_to_v33(conn) -> None:
    """Discussions de brainstorming : épinglage et lien à un dossier.

    - `pinned_at` : NULL = non épinglée. Une date plutôt qu'un booléen, pour que
      les épinglées gardent un ordre stable en tête de liste (l'ordre
      d'épinglage) au lieu de sauter à chaque message. Le plafond
      (`BRAINSTORM_MAX_PINNED`) n'est pas une contrainte SQL : il est tenu par
      l'UPDATE conditionnel de `db/brainstorm.pin_discussion`.
    - `folder_id` : la discussion ne puise plus que dans les documents de ce
      dossier et de ses sous-dossiers (`services/brainstorm._scope`). Même
      politique que `documents.folder_id`, `ON DELETE SET NULL` : supprimer le
      dossier délie la discussion, qui retombe sur toute la base — elle n'est
      jamais supprimée avec lui.

    Colonnes nullables : les discussions existantes restent non épinglées et
    sans dossier, rien à reprendre."""
    logger.info("Migration SQLite v33 démarrée")
    with conn:
        _ensure_column(conn, "brainstorm_discussions", "pinned_at", "DATETIME")
        _ensure_column(
            conn, "brainstorm_discussions", "folder_id",
            "INTEGER REFERENCES library_folders(id) ON DELETE SET NULL",
        )
    logger.info("Migration SQLite v33 terminée")


def _migrate_to_v34(conn) -> None:
    """Discussions de brainstorming : une seule page blanche.

    Rien n'empêchait de cliquer dix fois « Nouvelle discussion » : chaque clic
    insérait une discussion vide et la liste s'en remplissait. Depuis,
    `db/brainstorm.create_blank_discussion` rouvre la discussion vierge au lieu
    d'en créer une autre ; cette étape résorbe celles déjà empilées.

    Vierge = titre par défaut ET aucun message (compteur et table relus tous
    les deux : on supprime). Par utilisateur, la plus récente reste ; les autres
    partent, sauf celles que l'utilisateur a épinglées ou liées à un dossier —
    un geste de sa part. Pas de colonne ni d'index : la règle est tenue par
    l'INSERT conditionnel, comme le plafond d'épinglage."""
    from db.brainstorm import BLANK_TITLES

    logger.info("Migration SQLite v34 démarrée")
    marks = ", ".join("?" * len(BLANK_TITLES))
    rows = conn.execute(
        f"""SELECT id, user_id, pinned_at, folder_id FROM brainstorm_discussions b
            WHERE message_count = 0 AND title IN ({marks})
              AND NOT EXISTS (SELECT 1 FROM brainstorm_messages m WHERE m.discussion_id = b.id)
            ORDER BY updated_at DESC, id DESC""",
        BLANK_TITLES,
    ).fetchall()
    kept: set[int] = set()
    removed = 0
    with conn:
        for row in rows:
            user_id = int(row["user_id"])
            if user_id not in kept:
                kept.add(user_id)
                continue
            if row["pinned_at"] is not None or row["folder_id"] is not None:
                continue
            conn.execute("DELETE FROM brainstorm_discussions WHERE id=?", (row["id"],))
            removed += 1
    if removed:
        logger.info("Migration v34 : %s discussion(s) vierge(s) en double supprimée(s)", removed)
    logger.info("Migration SQLite v34 terminée")


def _migrate_to_v35(conn) -> None:
    """Module langues, méthode « feuilleton » (plan de refonte, § 5).

    Tables NEUVES uniquement : le flux hérité (lang_lessons, lang_sessions,
    lang_exercises_cache…) reste intact et continue de servir les langues hors
    pilote. `lang_profiles.flow` décide du flux d'un profil ; toute ligne
    existante reste 'legacy' — le passage d'une langue du pilote au feuilleton
    se fait au premier accès (services/lang_runs.ensure_feuilleton), pas ici,
    parce qu'il importe aussi les flashcards dans le lexique.

    Idempotente (CREATE … IF NOT EXISTS, _ensure_column) : rejouée sur une base
    déjà en v35, elle ne change rien (tests/test_migrations.py, D22).

    Trois familles :
      * référence (D1-D3), réinjectée depuis nwol/data/lang/ au démarrage, avec
        `source_version` (empreinte du fichier) pour détecter une mise à jour ;
      * contenu et traces (D4-D11, D16-D19), en cascade sur le profil ;
      * acquis (D12-D15), ce que l'apprenant sait, mot par mot et signe par signe.
    """
    logger.info("Migration SQLite v35 démarrée")
    with conn:
        # ── Référence (D1-D3) ────────────────────────────────────────────────
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_program_points (
                   language       TEXT NOT NULL,
                   point_id       TEXT NOT NULL,
                   ord            INTEGER NOT NULL,
                   cefr           TEXT NOT NULL,
                   kind           TEXT NOT NULL,
                   title          TEXT NOT NULL,
                   payload_json   TEXT NOT NULL,
                   source_version TEXT NOT NULL,
                   PRIMARY KEY (language, point_id)
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_lang_program_points_ord ON lang_program_points(language, ord)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_script_units (
                   script         TEXT NOT NULL,
                   unit_id        TEXT NOT NULL,
                   kind           TEXT NOT NULL,
                   display        TEXT NOT NULL,
                   payload_json   TEXT NOT NULL,
                   ord            INTEGER NOT NULL,
                   source_version TEXT NOT NULL,
                   PRIMARY KEY (script, unit_id)
               )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_placement_items (
                   language       TEXT NOT NULL,
                   item_id        TEXT NOT NULL,
                   ord            INTEGER NOT NULL,
                   payload_json   TEXT NOT NULL,
                   source_version TEXT NOT NULL,
                   PRIMARY KEY (language, item_id)
               )"""
        )
        # ── Feuilleton et épisodes (D4-D6) ───────────────────────────────────
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_story_bibles (
                   id              INTEGER PRIMARY KEY AUTOINCREMENT,
                   profile_id      INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
                   version         INTEGER NOT NULL DEFAULT 1,
                   characters_json TEXT NOT NULL,
                   setting         TEXT NOT NULL DEFAULT '',
                   comic_springs   TEXT NOT NULL DEFAULT '',
                   interests_json  TEXT,
                   register_notes  TEXT NOT NULL DEFAULT '',
                   source          TEXT NOT NULL DEFAULT 'gemma',
                   created_at      DATETIME DEFAULT (datetime('now'))
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_lang_story_bibles_profile ON lang_story_bibles(profile_id, version)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_story_arcs (
                   id              INTEGER PRIMARY KEY AUTOINCREMENT,
                   profile_id      INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
                   arc_n           INTEGER NOT NULL,
                   start_episode_n INTEGER NOT NULL,
                   beats_json      TEXT NOT NULL,
                   source          TEXT NOT NULL DEFAULT 'gemma',
                   created_at      DATETIME DEFAULT (datetime('now')),
                   UNIQUE(profile_id, arc_n)
               )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_episodes (
                   id               INTEGER PRIMARY KEY AUTOINCREMENT,
                   profile_id       INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
                   episode_n        INTEGER NOT NULL,
                   kind             TEXT NOT NULL DEFAULT 'normal',
                   program_point_id TEXT,
                   format           TEXT NOT NULL DEFAULT 'dialogue',
                   ladder_step      INTEGER NOT NULL DEFAULT 0,
                   params_json      TEXT,
                   title            TEXT NOT NULL DEFAULT '',
                   summary          TEXT NOT NULL DEFAULT '',
                   teaser           TEXT NOT NULL DEFAULT '',
                   lines_json       TEXT,
                   glossary_json    TEXT,
                   notes_json       TEXT,
                   point_json       TEXT,
                   aids_json        TEXT,
                   status           TEXT NOT NULL DEFAULT 'queued',
                   generation_json  TEXT,
                   created_at       DATETIME DEFAULT (datetime('now')),
                   ready_at         DATETIME,
                   first_played_at  DATETIME,
                   UNIQUE(profile_id, episode_n)
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_lang_episodes_status ON lang_episodes(profile_id, status)"
        )
        # ── Séances et événements (D7-D11) ───────────────────────────────────
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_runs (
                   id                     INTEGER PRIMARY KEY AUTOINCREMENT,
                   profile_id             INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
                   mode                   TEXT NOT NULL,
                   episode_id             INTEGER REFERENCES lang_episodes(id) ON DELETE SET NULL,
                   second_wave_episode_id INTEGER REFERENCES lang_episodes(id) ON DELETE SET NULL,
                   plan_json              TEXT NOT NULL,
                   absence_days           INTEGER,
                   status                 TEXT NOT NULL DEFAULT 'in_progress',
                   current_step           TEXT,
                   started_at             DATETIME DEFAULT (datetime('now')),
                   ended_at               DATETIME,
                   effective_seconds      INTEGER NOT NULL DEFAULT 0,
                   end_reason             TEXT,
                   feeling                TEXT,
                   study_date             TEXT
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_lang_runs_profile ON lang_runs(profile_id, started_at)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_run_steps (
                   id         INTEGER PRIMARY KEY AUTOINCREMENT,
                   run_id     INTEGER NOT NULL REFERENCES lang_runs(id) ON DELETE CASCADE,
                   step       TEXT NOT NULL,
                   started_at DATETIME,
                   ended_at   DATETIME,
                   seconds    INTEGER NOT NULL DEFAULT 0,
                   skipped    INTEGER NOT NULL DEFAULT 0,
                   signal     TEXT,
                   UNIQUE(run_id, step)
               )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_reveal_events (
                   id         INTEGER PRIMARY KEY AUTOINCREMENT,
                   run_id     INTEGER NOT NULL REFERENCES lang_runs(id) ON DELETE CASCADE,
                   episode_id INTEGER REFERENCES lang_episodes(id) ON DELETE CASCADE,
                   line_idx   INTEGER NOT NULL,
                   token_idx  INTEGER NOT NULL,
                   lexeme_id  INTEGER REFERENCES lang_lexicon(id) ON DELETE SET NULL,
                   pass       TEXT NOT NULL,
                   at         DATETIME DEFAULT (datetime('now')),
                   UNIQUE(run_id, episode_id, line_idx, token_idx, pass)
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_lang_reveal_events_run ON lang_reveal_events(run_id)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_item_attempts (
                   id            INTEGER PRIMARY KEY AUTOINCREMENT,
                   run_id        INTEGER NOT NULL REFERENCES lang_runs(id) ON DELETE CASCADE,
                   step          TEXT NOT NULL,
                   game_kind     TEXT NOT NULL,
                   item_ref      TEXT NOT NULL,
                   expected_json TEXT,
                   given_json    TEXT,
                   correct       INTEGER,
                   ms            INTEGER,
                   at            DATETIME DEFAULT (datetime('now')),
                   UNIQUE(run_id, step, item_ref)
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_lang_item_attempts_run ON lang_item_attempts(run_id)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_second_wave_ratings (
                   id         INTEGER PRIMARY KEY AUTOINCREMENT,
                   run_id     INTEGER NOT NULL REFERENCES lang_runs(id) ON DELETE CASCADE,
                   episode_id INTEGER REFERENCES lang_episodes(id) ON DELETE CASCADE,
                   line_idx   INTEGER NOT NULL,
                   typed      TEXT,
                   rating     TEXT NOT NULL,
                   UNIQUE(run_id, episode_id, line_idx)
               )"""
        )
        # ── Acquis (D12-D15) ─────────────────────────────────────────────────
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_lexicon (
                   id               INTEGER PRIMARY KEY AUTOINCREMENT,
                   profile_id       INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
                   form             TEXT NOT NULL,
                   lemma            TEXT NOT NULL,
                   translation      TEXT NOT NULL DEFAULT '',
                   pos              TEXT,
                   gender           TEXT,
                   pron             TEXT,
                   vocalized        TEXT,
                   transparent      INTEGER NOT NULL DEFAULT 0,
                   first_episode_n  INTEGER,
                   last_episode_n   INTEGER,
                   episodes_seen    INTEGER NOT NULL DEFAULT 0,
                   exposures        INTEGER NOT NULL DEFAULT 0,
                   reveals          INTEGER NOT NULL DEFAULT 0,
                   recognitions_ok  INTEGER NOT NULL DEFAULT 0,
                   recognitions_ko  INTEGER NOT NULL DEFAULT 0,
                   acquired_at      DATETIME,
                   card_id          INTEGER REFERENCES flashcards(id) ON DELETE SET NULL,
                   UNIQUE(profile_id, lemma)
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_lang_lexicon_form ON lang_lexicon(profile_id, form)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_script_progress (
                   profile_id      INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
                   script          TEXT NOT NULL,
                   unit_key        TEXT NOT NULL,
                   exposures       INTEGER NOT NULL DEFAULT 0,
                   recognitions_ok INTEGER NOT NULL DEFAULT 0,
                   recognitions_ko INTEGER NOT NULL DEFAULT 0,
                   episodes_seen   INTEGER NOT NULL DEFAULT 0,
                   last_episode_n  INTEGER,
                   acquired_at     DATETIME,
                   PRIMARY KEY (profile_id, script, unit_key)
               )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_program_progress (
                   profile_id           INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
                   point_id             TEXT NOT NULL,
                   status               TEXT NOT NULL,
                   introduced_episode_n INTEGER,
                   consolidated_at      DATETIME,
                   PRIMARY KEY (profile_id, point_id)
               )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_level_history (
                   id            INTEGER PRIMARY KEY AUTOINCREMENT,
                   profile_id    INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
                   at            DATETIME DEFAULT (datetime('now')),
                   cefr          TEXT NOT NULL,
                   program_order INTEGER NOT NULL,
                   source        TEXT NOT NULL
               )"""
        )
        # ── Qualité du contenu (D16-D17) ─────────────────────────────────────
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_vocalized_forms (
                   language         TEXT NOT NULL,
                   bare             TEXT NOT NULL,
                   stem_vocalized   TEXT NOT NULL,
                   status           TEXT NOT NULL DEFAULT 'candidat',
                   first_episode_id INTEGER REFERENCES lang_episodes(id) ON DELETE SET NULL,
                   occurrences      INTEGER NOT NULL DEFAULT 1,
                   reports          INTEGER NOT NULL DEFAULT 0,
                   PRIMARY KEY (language, bare, stem_vocalized)
               )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_reports (
                   id         INTEGER PRIMARY KEY AUTOINCREMENT,
                   profile_id INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
                   episode_id INTEGER REFERENCES lang_episodes(id) ON DELETE SET NULL,
                   line_idx   INTEGER,
                   token_idx  INTEGER,
                   kind       TEXT NOT NULL,
                   comment    TEXT NOT NULL DEFAULT '',
                   status     TEXT NOT NULL DEFAULT 'ouvert',
                   created_at DATETIME DEFAULT (datetime('now'))
               )"""
        )
        # ── Activité et analyse (D18-D19) ────────────────────────────────────
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_daily_activity (
                   profile_id        INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
                   study_date        TEXT NOT NULL,
                   effective_seconds INTEGER NOT NULL DEFAULT 0,
                   runs_completed    INTEGER NOT NULL DEFAULT 0,
                   rereads           INTEGER NOT NULL DEFAULT 0,
                   cards_reviewed    INTEGER NOT NULL DEFAULT 0,
                   reveals           INTEGER NOT NULL DEFAULT 0,
                   items_answered    INTEGER NOT NULL DEFAULT 0,
                   first_start_local TEXT,
                   counted           INTEGER NOT NULL DEFAULT 0,
                   PRIMARY KEY (profile_id, study_date)
               )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_weekly_analysis (
                   profile_id      INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
                   week_start      TEXT NOT NULL,
                   aggregates_json TEXT NOT NULL,
                   analysis_json   TEXT,
                   status          TEXT NOT NULL DEFAULT 'pending',
                   created_at      DATETIME DEFAULT (datetime('now')),
                   PRIMARY KEY (profile_id, week_start)
               )"""
        )
        # ── Colonnes ajoutées à lang_profiles (D20) ──────────────────────────
        # `flow` : 'legacy' par défaut — aucune ligne existante ne change de flux
        # dans la migration. Les compteurs partent de 0 (aucun épisode joué).
        _ensure_column(conn, "lang_profiles", "flow", "TEXT DEFAULT 'legacy'")
        _ensure_column(conn, "lang_profiles", "episode_n", "INTEGER DEFAULT 0")
        _ensure_column(conn, "lang_profiles", "program_order", "INTEGER DEFAULT 0")
        _ensure_column(conn, "lang_profiles", "ladder_step", "INTEGER DEFAULT 0")
        _ensure_column(conn, "lang_profiles", "interests_json", "TEXT")
        _ensure_column(conn, "lang_profiles", "onboarding_done", "INTEGER DEFAULT 0")
        _ensure_column(conn, "lang_profiles", "second_wave_started", "INTEGER DEFAULT 0")
        # Hors liste du plan, nécessaires à l'assembleur : épisode après lequel
        # le dernier bilan a eu lieu, respiration imposée après une reprise, et
        # file d'épisodes à relire quand l'apprenant accepte de reculer (§ 14.2).
        _ensure_column(conn, "lang_profiles", "last_bilan_episode_n", "INTEGER DEFAULT 0")
        _ensure_column(conn, "lang_profiles", "force_respiration", "INTEGER DEFAULT 0")
        _ensure_column(conn, "lang_profiles", "replay_queue_json", "TEXT")
    logger.info("Migration SQLite v35 terminée")


def _migrate_to_v36(conn) -> None:
    """Feuilleton : langue d'explication du profil (`explain_lang`).

    Clikoda écrivait tout en français, même pour une interface en anglais. La
    langue est désormais choisie au début du parcours (services/lang_runs.
    onboarding) puis figée. Les profils existants ont été écrits en français :
    'fr' par défaut, leur contenu reste cohérent."""
    logger.info("Migration SQLite v36 démarrée")
    with conn:
        _ensure_column(conn, "lang_profiles", "explain_lang", "TEXT DEFAULT 'fr'")
    logger.info("Migration SQLite v36 terminée")


def _migrate_to_v37(conn) -> None:
    """Révision éclair du sas d'entrée (`session_warmup_cards`), une ligne par carte.

    Le warm-up n'est pas noté : on garde le temps passé sur chaque face et le
    rythme que `services/warmup.py` en a tiré (rushed / steady / slow / drifted).
    Les rythmes sont stockés plutôt que recalculés : si les seuils changent, une
    séance passée reste lue comme elle a été jugée.

    En cascade sur la session (abandonner la séance emporte son warm-up) ; la
    carte peut disparaître depuis, la mesure reste."""
    logger.info("Migration SQLite v37 démarrée")
    with conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS session_warmup_cards (
                   id          INTEGER PRIMARY KEY AUTOINCREMENT,
                   session_id  INTEGER NOT NULL REFERENCES reading_sessions(id) ON DELETE CASCADE,
                   position    INTEGER NOT NULL,
                   card_id     INTEGER REFERENCES flashcards(id) ON DELETE SET NULL,
                   front_ms    INTEGER NOT NULL,
                   back_ms     INTEGER NOT NULL,
                   front_pace  TEXT NOT NULL,
                   back_pace   TEXT NOT NULL
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_session_warmup_cards_session "
            "ON session_warmup_cards(session_id)"
        )
    logger.info("Migration SQLite v37 terminée")


def _migrate_to_v38(conn) -> None:
    """Séances de PRATIQUE (quiz, langues) : une séance, sa courbe de jauges.

    Un quiz et une séance de langue mesurent l'apprenant comme une lecture, mais
    n'avaient aucune ligne à eux : ils finalisaient avec `session_id=None`, leurs
    réflexions n'étaient pas enregistrées et « Ma progression » ne les voyait pas.
    `reading_sessions` ne peut pas les accueillir (`document_id NOT NULL`, et dix
    tables qui la référencent supposent une lecture) : la pratique a sa table, et
    les deux tables qui racontent une séance (`metacog_history`,
    `session_reflections`) gagnent une colonne pour s'y rattacher.

    - `practice_sessions` : `kind` ('quiz' | 'lang'), la séance de langue d'origine
      (feuilleton ou flux hérité, une séance de pratique au plus chacune),
      l'amorce figée des jauges (`seed_json`), les réglages, l'analyse de Clikoda
      et `finalized_at` — le profil ne glisse qu'une fois par séance ;
    - `practice_session_gauges` : même forme que `session_gauges` ;
    - `quiz_session_answers` : les réponses d'un quiz, que rien ne gardait (la
      session vivait dans le navigateur)."""
    logger.info("Migration SQLite v38 démarrée")
    with conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS practice_sessions (
                   id              INTEGER PRIMARY KEY AUTOINCREMENT,
                   user_id         INTEGER NOT NULL DEFAULT 1 REFERENCES user(id) ON DELETE CASCADE,
                   kind            TEXT NOT NULL,
                   lang_run_id     INTEGER REFERENCES lang_runs(id) ON DELETE CASCADE,
                   lang_lesson_id  INTEGER REFERENCES lang_lessons(id) ON DELETE CASCADE,
                   started_at      DATETIME DEFAULT (datetime('now')),
                   ended_at        DATETIME,
                   duration_s      INTEGER,
                   seed_json       TEXT,
                   settings_json   TEXT,
                   analysis        TEXT,
                   details_json    TEXT,
                   finalized_at    DATETIME
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_practice_sessions_user "
            "ON practice_sessions(user_id, started_at)"
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_practice_sessions_lang_run "
            "ON practice_sessions(lang_run_id) WHERE lang_run_id IS NOT NULL"
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_practice_sessions_lang_lesson "
            "ON practice_sessions(lang_lesson_id) WHERE lang_lesson_id IS NOT NULL"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS practice_session_gauges (
                   id          INTEGER PRIMARY KEY AUTOINCREMENT,
                   session_id  INTEGER NOT NULL REFERENCES practice_sessions(id) ON DELETE CASCADE,
                   t           REAL NOT NULL,
                   gauge_name  TEXT NOT NULL,
                   value       REAL NOT NULL
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_practice_session_gauges_session "
            "ON practice_session_gauges(session_id)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS quiz_session_answers (
                   id                INTEGER PRIMARY KEY AUTOINCREMENT,
                   session_id        INTEGER NOT NULL REFERENCES practice_sessions(id) ON DELETE CASCADE,
                   position          INTEGER NOT NULL,
                   question_id       INTEGER,
                   question          TEXT NOT NULL,
                   question_type     TEXT,
                   category          TEXT,
                   source            TEXT,
                   document_id       INTEGER REFERENCES documents(id) ON DELETE SET NULL,
                   chapter_title     TEXT,
                   user_answer       TEXT NOT NULL DEFAULT '',
                   verdict           TEXT NOT NULL,
                   graded            INTEGER NOT NULL DEFAULT 1,
                   response_time_ms  INTEGER,
                   signals_json      TEXT,
                   UNIQUE(session_id, position)
               )"""
        )
        _ensure_column(
            conn, "metacog_history", "practice_session_id",
            "INTEGER REFERENCES practice_sessions(id) ON DELETE SET NULL",
        )
        _ensure_column(
            conn, "session_reflections", "practice_session_id",
            "INTEGER REFERENCES practice_sessions(id) ON DELETE CASCADE",
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_metacog_history_practice "
            "ON metacog_history(practice_session_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_session_reflections_practice "
            "ON session_reflections(practice_session_id)"
        )
    logger.info("Migration SQLite v38 terminée")


def _migrate_to_v39(conn) -> None:
    """Une matière par langue : l'ancienne matière « langues » est répartie, et
    toute matière enregistrée prend sa clé canonique (config/subjects.py).

    - `quiz_static_questions` : le vocabulaire anglais du catalogue passe de
      « langues » à « anglais » — c'était tout ce que la catégorie contenait ;
    - `documents.subject` : une valeur écrite autrement que sa clé (« Informatique »
      ou « Computer science », le libellé que recevait le document de
      démonstration) prend la clé ; un document « langues » prend la langue que
      nomment son nom, son résumé ou ses mots-clés, « culture » à défaut ;
    - `subject_profile` / `subject_history` : idem, et la maîtrise « langues »
      passe à « anglais » — le catalogue, seule source commune à toutes les
      bases, n'en posait pas d'autre. Deux lignes qui se rejoignent fusionnent.

    L'historique des séances (`practice_sessions`, `quiz_session_answers`) garde
    « langues » : c'est ce qui a été joué ce jour-là. Rejouable : une base déjà
    canonique ne change pas."""
    from config.subjects import (
        FALLBACK_SUBJECT,
        canonical_subject,
        detect_language,
        is_generic_language,
    )

    logger.info("Migration SQLite v39 démarrée")
    with conn:
        conn.execute(
            "UPDATE quiz_static_questions SET category = 'anglais' WHERE category = 'langues'"
        )
        for row in conn.execute(
            "SELECT id, filename, subject, auto_summary, keywords FROM documents "
            "WHERE TRIM(COALESCE(subject, '')) <> ''"
        ).fetchall():
            target = canonical_subject(row["subject"])
            if target is None and is_generic_language(row["subject"]):
                target = detect_language(" ".join(
                    str(row[key] or "") for key in ("filename", "auto_summary", "keywords")
                ))
            target = target or FALLBACK_SUBJECT
            if target != row["subject"]:
                conn.execute("UPDATE documents SET subject = ? WHERE id = ?", (target, row["id"]))

        names = {
            r["subject"] for r in conn.execute(
                "SELECT subject FROM subject_profile UNION SELECT subject FROM subject_history"
            ).fetchall()
        }
        for name in names:
            target = "anglais" if is_generic_language(name) else canonical_subject(name)
            if target is not None and target != name:
                _merge_subject(conn, name, target)
    logger.info("Migration SQLite v39 terminée")


def _migrate_to_v40(conn) -> None:
    """Feuilleton : leçon du point, expression écrite, traductions montrées.

    - `lang_point_lessons` : la leçon d'un point du programme, écrite par
      Clikoda une fois par (langue, point, langue d'explication) et PARTAGÉE
      entre profils ; `point_hash` est l'empreinte du point qu'elle explique —
      un point réécrit dans nwol/data/lang/ fait réécrire sa leçon ;
    - `lang_writings` : l'expression écrite d'une séance (une au plus, index
      unique partiel sur `run_id`), corrigée en arrière-plan ; en cascade sur
      le profil ;
    - `lang_line_reveals` : « traduction montrée » d'une réplique pendant une
      lecture (`via` : la réplique seule, ou « Tout traduire »). Une table à
      part plutôt qu'un jeton -1 dans `lang_reveal_events` : en Python,
      `tokens[-1]` désignerait le dernier mot de la réplique.

    Tables neuves uniquement : rejouée, la migration ne change rien."""
    logger.info("Migration SQLite v40 démarrée")
    with conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_point_lessons (
                   id              INTEGER PRIMARY KEY AUTOINCREMENT,
                   language        TEXT NOT NULL,
                   point_id        TEXT NOT NULL,
                   explain_lang    TEXT NOT NULL DEFAULT 'fr',
                   status          TEXT NOT NULL DEFAULT 'ready',
                   lesson_json     TEXT,
                   point_hash      TEXT NOT NULL DEFAULT '',
                   model           TEXT,
                   attempts        INTEGER NOT NULL DEFAULT 0,
                   generation_json TEXT,
                   created_at      DATETIME DEFAULT (datetime('now')),
                   updated_at      DATETIME DEFAULT (datetime('now')),
                   UNIQUE(language, point_id, explain_lang)
               )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_writings (
                   id              INTEGER PRIMARY KEY AUTOINCREMENT,
                   profile_id      INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
                   run_id          INTEGER REFERENCES lang_runs(id) ON DELETE CASCADE,
                   episode_id      INTEGER REFERENCES lang_episodes(id) ON DELETE SET NULL,
                   task_json       TEXT NOT NULL,
                   text            TEXT NOT NULL DEFAULT '',
                   checks_json     TEXT,
                   status          TEXT NOT NULL DEFAULT 'pending',
                   feedback_json   TEXT,
                   generation_json TEXT,
                   created_at      DATETIME DEFAULT (datetime('now')),
                   corrected_at    DATETIME,
                   seen_at         DATETIME
               )"""
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_lang_writings_run ON lang_writings(run_id) "
            "WHERE run_id IS NOT NULL"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_lang_writings_profile ON lang_writings(profile_id, status)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_line_reveals (
                   id         INTEGER PRIMARY KEY AUTOINCREMENT,
                   run_id     INTEGER NOT NULL REFERENCES lang_runs(id) ON DELETE CASCADE,
                   episode_id INTEGER NOT NULL REFERENCES lang_episodes(id) ON DELETE CASCADE,
                   line_idx   INTEGER NOT NULL,
                   pass       TEXT NOT NULL,
                   via        TEXT NOT NULL DEFAULT 'line',
                   at         DATETIME DEFAULT (datetime('now')),
                   UNIQUE(run_id, episode_id, line_idx, pass)
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_lang_line_reveals_run ON lang_line_reveals(run_id)"
        )
    logger.info("Migration SQLite v40 terminée")


def _migrate_to_v41(conn) -> None:
    """Flashcards : la matière survit au document, et plus de carte automatique
    qui renvoie au document.

    - `flashcards.subject` : la matière du document, copiée sur ses cartes au
      moment où il est supprimé (`db/documents.delete_document`). Jusqu'ici une
      carte dont le document avait disparu (`document_id = NULL`) n'avait plus de
      matière, et le sas d'entrée ne savait plus à quel cours elle appartenait ;
    - les cartes AUTOMATIQUES (`source = 'auto'`) dont le recto ou le verso renvoie
      au document (« according to the text », « Based on Table 3.5 », « mentionnés
      dans le texte », cf. `utils.text.document_reference`) sont supprimées : le
      sas les sert sans le document, l'élève ne peut que deviner. Une carte
      manuelle reste — l'élève l'a voulue telle quelle. Les deux tables qui
      pointent vers `flashcards` (`lang_lexicon`, `session_warmup_cards`) sont en
      `ON DELETE SET NULL`.

    Rejouable : la colonne n'est ajoutée qu'une fois, et une base purgée n'a plus
    de carte à supprimer."""
    from utils.text import document_reference

    logger.info("Migration SQLite v41 démarrée")
    with conn:
        _ensure_column(conn, "flashcards", "subject", "TEXT")
        doomed = []
        for row in conn.execute(
            "SELECT id, front, back FROM flashcards WHERE source = 'auto'"
        ).fetchall():
            reference = document_reference(row["front"]) or document_reference(row["back"])
            if reference:
                doomed.append(int(row["id"]))
                logger.info("Carte automatique id=%s : renvoi au document « %s »", row["id"], reference)
        if doomed:
            conn.executemany("DELETE FROM flashcards WHERE id = ?", [(card_id,) for card_id in doomed])
            logger.info(
                "Migration v41 : %d carte(s) automatique(s) qui renvoient au document "
                "supprimée(s) : ids=%s", len(doomed), doomed,
            )
    logger.info("Migration SQLite v41 terminée")


def _migrate_to_v42(conn) -> None:
    """Les intervalles d'une séance de langue (`lang_run_pace`), où se lit son attention.

    L'attention d'une séance de langue se lisait dans le temps de réponse de
    chaque item, compté depuis l'OUVERTURE de la page : sur une page de jeux, la
    cinquième question « durait » toute la page, chaque réponse au-delà de 12 s
    coûtait jusqu'à 6 points, et une série d'erreurs autant — la jauge
    s'effondrait chez un apprenant qui lisait simplement avant de répondre. Elle
    se lit désormais dans les intervalles — de l'ouverture d'une page ou d'une
    réponse jusqu'à la réponse suivante ou à la page suivante —, avec la part de
    chacun passée sans un geste (souris, défilement, clavier, clic). Une ligne
    par intervalle, jugée à la clôture (`services.lang_runs._run_measures`) ;
    `started_ms`, l'horloge du client au début de l'intervalle, fait qu'un lot
    d'événements renvoyé ne le compte pas deux fois.

    Rejouable : `CREATE … IF NOT EXISTS`."""
    logger.info("Migration SQLite v42 démarrée")
    with conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_run_pace (
                   id         INTEGER PRIMARY KEY AUTOINCREMENT,
                   run_id     INTEGER NOT NULL REFERENCES lang_runs(id) ON DELETE CASCADE,
                   step       TEXT NOT NULL,
                   origin     TEXT NOT NULL,
                   started_ms INTEGER NOT NULL,
                   elapsed_s  REAL NOT NULL DEFAULT 0,
                   idle_s     REAL NOT NULL DEFAULT 0,
                   at_s       REAL NOT NULL DEFAULT 0,
                   UNIQUE(run_id, step, started_ms)
               )"""
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_lang_run_pace_run ON lang_run_pace(run_id)")
    logger.info("Migration SQLite v42 terminée")


def _migrate_to_v43(conn) -> None:
    """Le sens du LEMME au lexique (`lang_lexicon.lemma_translation`).

    Un mot n'y gardait que sa traduction DANS LE TEXTE où on l'avait rencontré :
    « tener » restait « Nous avons », « be » restait « était ». Sa carte — le
    lemme au recto, l'infinitif pour un verbe — montrait cette forme conjuguée
    au verso, et la consigne d'écriture aussi. Le glossaire donne désormais le
    sens du lemme lui-même (un verbe se traduit par un infinitif) : c'est lui
    que la carte et la consigne affichent ; la traduction dans le texte reste
    celle de la bulle. Un mot déjà inscrit n'en a pas : s'il reparaît dans un
    épisode, il est reglosé pour le recevoir (`lang_episodes.glossary_request`)
    et sa carte est corrigée au passage (`lang_progress.ensure_lexemes`).

    Rejouable : la colonne n'est ajoutée qu'une fois."""
    logger.info("Migration SQLite v43 démarrée")
    with conn:
        _ensure_column(conn, "lang_lexicon", "lemma_translation", "TEXT")
    logger.info("Migration SQLite v43 terminée")


def _migrate_to_v44(conn) -> None:
    """Le marque-page de reprise (`documents.bookmark_page`).

    Le lecteur s'ouvrait toujours en page 1, et l'accroche du sas parlait de la
    page 1, alors que la visite guidée promet « tu rouvriras là où tu t'es
    arrêté ». `last_page` ne peut pas tenir ce rôle : c'est une position
    PASSIVE, réécrite à chaque fermeture par la page dominante du moment — une
    séance passée à feuilleter l'annexe la déplacerait. Le marque-page, lui,
    est posé par l'élève, un seul par document, et il se déplace : le lecteur
    s'y ouvre, l'accroche porte sur sa page, et le temps restant
    (`services/reading_pace.remaining`) en part. NULL = aucun marque-page, et
    le lecteur s'ouvre en page 1 comme avant. Aucune position existante n'est
    convertie : ce serait poser à la place de l'élève un repère qu'il n'a pas
    choisi.

    Rejouable : la colonne n'est ajoutée qu'une fois."""
    logger.info("Migration SQLite v44 démarrée")
    with conn:
        _ensure_column(conn, "documents", "bookmark_page", "INTEGER")
    logger.info("Migration SQLite v44 terminée")


def _migrate_to_v45(conn) -> None:
    """La prise de notes du lecteur : étiquettes, styles, notes, post-it, signets.

    Le lecteur ne savait faire qu'un surlignage jaune : `reader_highlights.color`
    valait toujours « key », et cliquer sur un surlignage le supprimait. Il n'y
    avait ni note, ni étiquette, ni carnet. Cette étape ajoute :

    - `annotation_labels` : les étiquettes de l'élève (« Important »,
      « Définition »… puis les siennes), chacune avec une couleur de la palette
      fermée (`settings.ANNOTATION_COLORS`). `preset` nomme une étiquette semée
      (NULL = créée par l'élève) ; `name` NULL = le nom traduit du preset, qui
      suit la langue de l'interface ;
    - sur `reader_highlights` : `label_id` (SET NULL quand l'étiquette est
      supprimée — le passage reste, en couleur neutre), `style` (surligné,
      souligné, barré, encadré), `note` (le commentaire de l'élève) et
      `updated_at` ;
    - `reader_notes` : les post-it (posés sur la page, en points PDF origine
      haut-gauche ; sans géométrie pour un fichier de code) et les signets (un
      par page au plus, index unique partiel).

    Données : les étiquettes prédéfinies sont semées pour chaque utilisateur
    existant (une base neuve n'en a pas encore : services/annotations les sème
    à la demande), et chaque surlignage reçoit l'étiquette qui correspond à son
    ancienne couleur (`settings.ANNOTATION_LEGACY_COLOR_PRESETS`). La colonne
    `color` reste, historique : elle est encore validée et renvoyée.

    Rejouable : `CREATE … IF NOT EXISTS`, colonnes ajoutées une fois, semis en
    `INSERT OR IGNORE` (unique par utilisateur et preset), et le report ne
    touche que les surlignages encore sans étiquette ni `updated_at`."""
    from config.settings import ANNOTATION_LEGACY_COLOR_PRESETS, ANNOTATION_PRESETS

    logger.info("Migration SQLite v45 démarrée")
    with conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS annotation_labels (
                   id         INTEGER PRIMARY KEY AUTOINCREMENT,
                   user_id    INTEGER NOT NULL REFERENCES user(id) ON DELETE CASCADE,
                   preset     TEXT,
                   name       TEXT,
                   color      TEXT NOT NULL,
                   position   INTEGER NOT NULL DEFAULT 0,
                   created_at DATETIME DEFAULT (datetime('now')),
                   UNIQUE(user_id, preset)
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_annotation_labels_user ON annotation_labels(user_id, position)"
        )
        _ensure_column(
            conn, "reader_highlights", "label_id",
            "INTEGER REFERENCES annotation_labels(id) ON DELETE SET NULL",
        )
        _ensure_column(conn, "reader_highlights", "style", "TEXT NOT NULL DEFAULT 'highlight'")
        _ensure_column(conn, "reader_highlights", "note", "TEXT")
        _ensure_column(conn, "reader_highlights", "updated_at", "DATETIME")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS reader_notes (
                   id          INTEGER PRIMARY KEY AUTOINCREMENT,
                   user_id     INTEGER NOT NULL REFERENCES user(id) ON DELETE CASCADE,
                   document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                   page        INTEGER NOT NULL,
                   kind        TEXT NOT NULL CHECK (kind IN ('sticky', 'signet')),
                   x           REAL,
                   y           REAL,
                   body        TEXT NOT NULL DEFAULT '',
                   label_id    INTEGER REFERENCES annotation_labels(id) ON DELETE SET NULL,
                   created_at  DATETIME DEFAULT (datetime('now')),
                   updated_at  DATETIME DEFAULT (datetime('now'))
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_reader_notes_user_doc ON reader_notes(user_id, document_id, page)"
        )
        conn.execute(
            """CREATE UNIQUE INDEX IF NOT EXISTS idx_reader_notes_signet
               ON reader_notes(user_id, document_id, page) WHERE kind = 'signet'"""
        )

        users = [int(row["id"]) for row in conn.execute("SELECT id FROM user").fetchall()]
        for user_id in users:
            conn.executemany(
                """INSERT OR IGNORE INTO annotation_labels (user_id, preset, color, position)
                   VALUES (?, ?, ?, ?)""",
                [(user_id, preset, color, position) for position, (preset, color) in enumerate(ANNOTATION_PRESETS)],
            )
        # Une couleur inconnue ou NULL valait « key » (db/reader_highlights).
        mapping = ANNOTATION_LEGACY_COLOR_PRESETS
        preset_of = "CASE reader_highlights.color " + " ".join("WHEN ? THEN ?" for _ in mapping) + " ELSE ? END"
        relabelled = conn.execute(
            f"""UPDATE reader_highlights
                SET label_id = (SELECT l.id FROM annotation_labels l
                                WHERE l.user_id = reader_highlights.user_id AND l.preset = {preset_of})
                WHERE label_id IS NULL AND updated_at IS NULL""",
            (*(value for pair in mapping.items() for value in pair), mapping["key"]),
        ).rowcount
        dated = conn.execute(
            "UPDATE reader_highlights SET updated_at = created_at WHERE updated_at IS NULL"
        ).rowcount
        logger.info(
            "Migration v45 : étiquettes prédéfinies semées pour %d utilisateur(s), "
            "%d surlignage(s) rattaché(s) à l'étiquette de leur couleur, %d daté(s)",
            len(users), int(relabelled or 0), int(dated or 0),
        )
    logger.info("Migration SQLite v45 terminée")


def _migrate_to_v46(conn) -> None:
    """Une lecture quittée en fermant le logiciel se clôt au démarrage suivant
    (`reading_sessions.analysis`, `reading_sessions.finalized_at`).

    Une séance n'était close que par « Terminer » : fermer la fenêtre en pleine
    lecture la laissait ouverte pour toujours, « Session en cours » dans la frise
    de « Ma progression », jamais mesurée dans le profil. Elle est désormais
    close et finalisée au démarrage suivant, comme si l'élève avait passé les
    questions du sas de sortie (services/session). Deux colonnes le permettent :

    * `finalized_at` — la finalisation a eu lieu (une seule fois, comme
      `practice_sessions.finalized_at`). Une séance close mais jamais finalisée
      (logiciel fermé dans le sas de sortie) se reconnaît à elle ;
    * `analysis` — le bilan de Clikoda, persisté comme celui d'un quiz ou d'une
      séance de langue : celui d'une séance reprise au démarrage n'a été lu par
      personne, il se relit dans le détail de la séance.

    Les séances déjà closes sont réputées finalisées (`finalized_at` = leur
    clôture) : la reprise ne rejoue pas l'historique. Rejouable : les colonnes ne
    sont ajoutées qu'une fois, et la date n'est posée que là où elle manque."""
    logger.info("Migration SQLite v46 démarrée")
    with conn:
        _ensure_column(conn, "reading_sessions", "analysis", "TEXT")
        _ensure_column(conn, "reading_sessions", "finalized_at", "DATETIME")
        dated = conn.execute(
            "UPDATE reading_sessions SET finalized_at = ended_at "
            "WHERE finalized_at IS NULL AND ended_at IS NOT NULL"
        ).rowcount
        logger.info("Migration v46 : %d séance(s) close(s) réputée(s) finalisée(s)", int(dated or 0))
    logger.info("Migration SQLite v46 terminée")


def _migrate_to_v47(conn) -> None:
    """Clikoda relit les flashcards une fois par semaine (`flashcard_checks`).

    Une carte créée sur une réponse fausse, une question ambiguë ou une formule
    cassée restait telle quelle : rien ne revenait dessus. La relecture
    hebdomadaire (services/flashcard_check) garde ici, carte par carte, ce
    qu'elle a conclu :

    * `checked_key` — la clé de doublon de la carte au moment de la relecture :
      une carte modifiée depuis ne la porte plus, elle sera relue ;
    * `status` — `ok`, `suggested` (une proposition attend l'élève), `accepted`
      ou `dismissed` ;
    * `kind` — ce qui est proposé : `fix`, une version corrigée (`front`,
      `back`) ; `remove`, la suppression d'une carte qui renvoie à un contexte
      absent de la carte (un passage, une figure, un exemple du document lu)
      et que rien sur la carte ne permet de rendre autonome ;
    * `reason` — la raison, pour l'élève. Rien n'est réécrit ni supprimé sans
      son accord.

    Une table à part plutôt que des colonnes sur `flashcards` : la relecture
    est un avis sur la carte, pas la carte ; supprimer la carte l'emporte
    (ON DELETE CASCADE). Rejouable : `CREATE … IF NOT EXISTS`."""
    logger.info("Migration SQLite v47 démarrée")
    with conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS flashcard_checks (
                   card_id     INTEGER PRIMARY KEY REFERENCES flashcards(id) ON DELETE CASCADE,
                   checked_key TEXT NOT NULL,
                   checked_at  DATETIME NOT NULL DEFAULT (datetime('now')),
                   status      TEXT NOT NULL CHECK (status IN ('ok', 'suggested', 'accepted', 'dismissed')),
                   kind        TEXT CHECK (kind IN ('fix', 'remove')),
                   front       TEXT,
                   back        TEXT,
                   reason      TEXT
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_flashcard_checks_status ON flashcard_checks(status)"
        )
    logger.info("Migration SQLite v47 terminée")


def _migrate_to_v48(conn) -> None:
    """Une flashcard garde le passage d'où elle vient (`source_page`, `source_quote`).

    Une carte créée depuis une sélection de texte du lecteur (B8) naît d'un
    passage précis : sans lui, la carte perdait sa source — on ne pouvait ni
    rouvrir la page, ni revoir la phrase exacte qui l'avait inspirée. Les
    autres cartes (manuelles, automatiques, de langue) n'ont pas de passage :
    NULL, comme les cartes existantes, que rien ne réécrit.

    Deux colonnes facultatives sur `flashcards`, et non une table : le passage
    est une propriété de la carte, il part avec elle. Rejouable :
    `_ensure_column` n'ajoute que ce qui manque."""
    logger.info("Migration SQLite v48 démarrée")
    with conn:
        _ensure_column(conn, "flashcards", "source_page", "INTEGER")
        _ensure_column(conn, "flashcards", "source_quote", "TEXT")
    logger.info("Migration SQLite v48 terminée")


def _migrate_to_v49(conn) -> None:
    """Une séance de lecture garde son mode, et ses changements de mode (lot D).

    Les modes de lecture (Lecture, Étude) ne vivent pas la même séance : la
    Lecture n'a ni sas ni question, et pèse moins sur le profil. Le profil doit
    donc savoir, à la finalisation, dans quel mode la séance a été lue — et
    l'élève peut changer de mode en cours de route, depuis le lecteur :

    * `reading_sessions.mode` — le mode courant de la séance. Les séances
      d'avant les modes ont été lues comme l'Étude d'aujourd'hui : 'etude' ;
    * `reading_mode_changes` — un journal daté (le mode d'ouverture, puis
      chaque changement), d'où vient le poids de la séance, au temps passé
      dans chaque mode. Il part avec sa séance (ON DELETE CASCADE).

    Rejouable : `_ensure_column` et `CREATE … IF NOT EXISTS`."""
    logger.info("Migration SQLite v49 démarrée")
    with conn:
        _ensure_column(conn, "reading_sessions", "mode", "TEXT NOT NULL DEFAULT 'etude'")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS reading_mode_changes (
                   id          INTEGER PRIMARY KEY AUTOINCREMENT,
                   session_id  INTEGER NOT NULL REFERENCES reading_sessions(id) ON DELETE CASCADE,
                   mode        TEXT NOT NULL,
                   changed_at  DATETIME NOT NULL DEFAULT (datetime('now'))
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_reading_mode_changes_session ON reading_mode_changes(session_id, id)"
        )
    logger.info("Migration SQLite v49 terminée")


def _migrate_to_v50(conn) -> None:
    """Le mode Intensif (lot G) : les unités de lecture et leur validation.

    L'Intensif vérifie la compréhension unité par unité (un paragraphe, à
    défaut un tiers de page) et ne valide une page qu'à son passage :

    * `reading_units` — le cache du découpage d'une page (pdf_viewer/units) :
      empreinte du fichier, page, version du découpage, et pour chaque unité son
      rang, sa boîte et l'empreinte de son texte (jamais le texte lui-même) ;
    * `intensive_progress` — par unité : « valid » ou « review » (passée par
      « Je bloque »), avec l'empreinte du fichier et celle de la page au moment
      de la validation. Un PDF remplacé ne perd que les pages dont le texte a
      changé. Part avec son document (ON DELETE CASCADE) ;
    * `intensive_documents` — la page de départ choisie par « Commencer à un
      chapitre ».

    Rejouable : `CREATE … IF NOT EXISTS`."""
    logger.info("Migration SQLite v50 démarrée")
    with conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS reading_units (
                   content_hash TEXT NOT NULL,
                   page         INTEGER NOT NULL,
                   version      INTEGER NOT NULL,
                   units_json   TEXT NOT NULL,
                   PRIMARY KEY (content_hash, page)
               )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS intensive_progress (
                   document_id  INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                   page         INTEGER NOT NULL,
                   rank         INTEGER NOT NULL,
                   status       TEXT NOT NULL CHECK (status IN ('valid', 'review')),
                   content_hash TEXT,
                   page_hash    TEXT NOT NULL,
                   updated_at   DATETIME NOT NULL DEFAULT (datetime('now')),
                   PRIMARY KEY (document_id, page, rank)
               )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS intensive_documents (
                   document_id INTEGER PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
                   start_page  INTEGER NOT NULL DEFAULT 1,
                   updated_at  DATETIME NOT NULL DEFAULT (datetime('now'))
               )"""
        )
    logger.info("Migration SQLite v50 terminée")


def _migrate_to_v51(conn) -> None:
    """Les erreurs de langue deviennent des exercices (lot G, G7).

    Une erreur relevée par la correction d'une expression écrite ne vivait que
    dans sa correction (`lang_writings.feedback_json`) : rien ne la faisait
    retravailler. Deux tables :

    * `lang_error_items` — l'erreur et son détail (passage fautif, correction,
      explication, phrase, type, source) avec ses compteurs de quiz ; la même
      erreur (même passage, même correction) revue gagne une occurrence. Part
      avec son profil de langue (ON DELETE CASCADE) ;
    * `lang_quiz_items` — les questions de langue de la page Quiz, à identifiant
      STABLE par source (`source_ref` : une erreur, une case de leçon, un
      exemple, un mot) : la même garde son id d'une séance à l'autre, ce qui
      fait tourner le stock (`quiz_exposures`) et laisse la copie du serveur
      faire foi à la correction.

    Les erreurs des expressions écrites déjà corrigées sont reprises, avec la
    règle des nouvelles (core/lang_errors.clean_error : passage et correction
    bornés, phrase et explication coupées) ; un `feedback_json` illisible est
    passé.

    Rejouable : `CREATE … IF NOT EXISTS`, et la reprise insère `OR IGNORE` —
    une erreur déjà là ne gagne pas d'occurrence au second passage."""
    import json

    from core.lang_errors import clean_error

    logger.info("Migration SQLite v51 démarrée")
    with conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_error_items (
                   id           INTEGER PRIMARY KEY AUTOINCREMENT,
                   profile_id   INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
                   language     TEXT NOT NULL,
                   original     TEXT NOT NULL,
                   correction   TEXT NOT NULL,
                   explanation  TEXT NOT NULL DEFAULT '',
                   sentence     TEXT NOT NULL DEFAULT '',
                   error_type   TEXT NOT NULL DEFAULT '',
                   source       TEXT NOT NULL DEFAULT 'writing',
                   source_id    INTEGER,
                   occurrences  INTEGER NOT NULL DEFAULT 1,
                   quiz_served  INTEGER NOT NULL DEFAULT 0,
                   quiz_right   INTEGER NOT NULL DEFAULT 0,
                   quiz_wrong   INTEGER NOT NULL DEFAULT 0,
                   created_at   DATETIME NOT NULL DEFAULT (datetime('now')),
                   last_seen_at DATETIME NOT NULL DEFAULT (datetime('now')),
                   UNIQUE (profile_id, original, correction)
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_lang_error_items_profile ON lang_error_items(profile_id, last_seen_at)"
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_quiz_items (
                   id            INTEGER PRIMARY KEY AUTOINCREMENT,
                   profile_id    INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
                   language      TEXT NOT NULL,
                   source_ref    TEXT NOT NULL,
                   kind          TEXT NOT NULL,
                   question_type TEXT NOT NULL,
                   question      TEXT NOT NULL,
                   choices_json  TEXT,
                   answer        TEXT NOT NULL,
                   created_at    DATETIME NOT NULL DEFAULT (datetime('now')),
                   UNIQUE (profile_id, source_ref)
               )"""
        )
        rows = conn.execute(
            """SELECT w.id, w.profile_id, w.text, w.feedback_json, p.language,
                      COALESCE(w.corrected_at, w.created_at, datetime('now')) AS seen
               FROM lang_writings w JOIN lang_profiles p ON p.id = w.profile_id
               WHERE w.status = 'ready' AND w.feedback_json IS NOT NULL"""
        ).fetchall()
        kept = 0
        for row in rows:
            try:
                feedback = json.loads(row["feedback_json"])
            except (TypeError, ValueError):
                continue
            errors = feedback.get("errors") if isinstance(feedback, dict) else None
            if not isinstance(errors, list):
                continue
            for raw in errors:
                error = clean_error(raw, row["text"] or "")
                if error is None:
                    continue
                cur = conn.execute(
                    """INSERT OR IGNORE INTO lang_error_items
                           (profile_id, language, original, correction, explanation, sentence, error_type,
                            source, source_id, created_at, last_seen_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, 'writing', ?, ?, ?)""",
                    (row["profile_id"], row["language"], error["original"], error["correction"],
                     error["explanation"], error["sentence"], error["error_type"], row["id"],
                     row["seen"], row["seen"]),
                )
                kept += cur.rowcount
        if kept:
            logger.info("Migration v51 : %d erreur(s) d'expressions écrites reprise(s) en exercices", kept)
    logger.info("Migration SQLite v51 terminée")


def _migrate_to_v52(conn) -> None:
    """« Retrouvailles », le défi de vocabulaire du jour (lot J).

    Chaque jour, par langue, quelques mots que l'apprenant a rencontrés ou mal
    écrits, à retrouver depuis un indice de sens. Une table :

    * `lang_reunions` — le défi d'un jour : ses mots (la réponse reste côté
      serveur : l'interface ne la voit qu'une fois le mot retrouvé ou perdu),
      les essais, l'état. Un seul par jour et par langue
      (UNIQUE(profile_id, language, day)). Part avec son profil de langue
      (ON DELETE CASCADE).

    Rejouable : `CREATE … IF NOT EXISTS`."""
    logger.info("Migration SQLite v52 démarrée")
    with conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS lang_reunions (
                   id            INTEGER PRIMARY KEY AUTOINCREMENT,
                   profile_id    INTEGER NOT NULL REFERENCES lang_profiles(id) ON DELETE CASCADE,
                   language      TEXT NOT NULL,
                   day           TEXT NOT NULL,
                   words_json    TEXT NOT NULL,
                   progress_json TEXT NOT NULL DEFAULT '[]',
                   status        TEXT NOT NULL DEFAULT 'playing' CHECK (status IN ('playing', 'done')),
                   created_at    DATETIME NOT NULL DEFAULT (datetime('now')),
                   finished_at   DATETIME,
                   UNIQUE (profile_id, language, day)
               )"""
        )
    logger.info("Migration SQLite v52 terminée")


def _merge_subject(conn, old: str, new: str) -> None:
    """Renomme la matière `old` en `new` (niveaux et historique). Si l'apprenant
    a déjà `new`, les deux lignes fusionnent : effectifs additionnés, niveau
    moyen pondéré par le nombre de questions de chacune."""
    conn.execute("UPDATE subject_history SET subject = ? WHERE subject = ?", (new, old))
    for row in conn.execute("SELECT * FROM subject_profile WHERE subject = ?", (old,)).fetchall():
        kept = conn.execute(
            "SELECT * FROM subject_profile WHERE user_id = ? AND subject = ?", (row["user_id"], new),
        ).fetchone()
        if kept is None:
            conn.execute(
                "UPDATE subject_profile SET subject = ? WHERE user_id = ? AND subject = ?",
                (new, row["user_id"], old),
            )
            continue
        moved, stayed = int(row["questions_count"] or 0), int(kept["questions_count"] or 0)
        level = (
            (float(row["level"]) * moved + float(kept["level"]) * stayed) / (moved + stayed)
            if moved + stayed else float(kept["level"])
        )
        conn.execute(
            """UPDATE subject_profile
               SET level = ?, questions_count = questions_count + ?,
                   correct_count = correct_count + ?,
                   updated_at = MAX(COALESCE(updated_at, ''), COALESCE(?, ''))
               WHERE user_id = ? AND subject = ?""",
            (level, moved, int(row["correct_count"] or 0), row["updated_at"], row["user_id"], new),
        )
        conn.execute(
            "DELETE FROM subject_profile WHERE user_id = ? AND subject = ?", (row["user_id"], old),
        )
