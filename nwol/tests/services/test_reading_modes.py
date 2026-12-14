# test_reading_modes.py — Les modes de lecture (lot D).
#
# Une définition unique (config/settings.READING_MODES), lue par drapeaux. Le
# mode se règle une fois (préférence) ; une séance garde son mode et ses
# changements, et pèse sur le profil au prorata du temps passé dans chacun. Une
# séance surtout en Lecture ne compte pas dans `sessions_count` : elle ne
# ralentit pas ce qu'apprennent les séances d'Étude.
import pytest

from config import settings


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    import db
    from db import close_connection
    from db.schema import initialize_schema

    close_connection()
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "nwol.db"))
    initialize_schema()
    yield
    close_connection()


def _session(mode_key: str | None = None) -> int:
    from db.documents import upsert_document
    from services import preferences, session

    if mode_key:
        preferences.update_preferences({"reading_mode": mode_key})
    doc_id = upsert_document("/tmp/modes.pdf", "modes.pdf", 3, "pdfium_scroll", False)
    return session.start_session(doc_id)["session_id"]


def _backdate(session_id: int, spans: list[tuple[str, int]], total_min: int) -> None:
    """Réécrit le journal : `spans` = [(mode, minute de début)], séance de
    `total_min` minutes."""
    from datetime import datetime, timedelta, timezone

    from db import get_connection

    # Comme en vrai : début et journal en UTC (SQLite), fin à l'heure locale
    # (`db.sessions.end_session`).
    start = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
    ended_local = (start + timedelta(minutes=total_min)).astimezone().replace(tzinfo=None).isoformat()
    conn = get_connection()
    with conn:
        conn.execute("DELETE FROM reading_mode_changes WHERE session_id=?", (session_id,))
        conn.execute(
            "UPDATE reading_sessions SET started_at='2026-12-09 10:00:00', ended_at=? WHERE id=?",
            (ended_local, session_id),
        )
        for mode, minute in spans:
            conn.execute(
                "INSERT INTO reading_mode_changes (session_id, mode, changed_at) "
                "VALUES (?, ?, datetime('2026-12-09 10:00:00', ?))",
                (session_id, mode, f"+{minute} minutes"),
            )


def test_the_definition_is_one_table_of_flags():
    lecture, etude = settings.READING_MODES["lecture"], settings.READING_MODES["etude"]
    assert not (lecture.entry_sas or lecture.exit_sas or lecture.questions or lecture.spontaneous or lecture.auto_flashcards)
    assert lecture.profile_weight == 0.25 and not lecture.counts_as_session and lecture.submodes == ()
    assert etude.submodes == settings.ASSISTANT_MODES and etude.profile_weight == 1.0
    intensif = settings.READING_MODES["intensif"]
    assert intensif.intensive and intensif.entry_sas and intensif.exit_sas and not intensif.spontaneous
    assert settings.READING_MODES_VISIBLE == ("lecture", "etude", "intensif")  # visible depuis G9


def test_the_mode_is_one_preference_and_the_catalogue_serves_it(fresh_db, client=None):
    from services import preferences, reading_modes

    assert reading_modes.current().key == settings.READING_MODE_DEFAULT
    preferences.update_preferences({"reading_mode": "lecture", "assistant_submode": "coach"})
    catalogue = reading_modes.catalogue()
    assert catalogue["current"] == "lecture" and catalogue["submode"] == ""  # pas de sous-mode en Lecture
    assert set(catalogue["modes"]) == set(settings.READING_MODES_VISIBLE)
    assert catalogue["modes"]["lecture"]["questions"] is False
    preferences.update_preferences({"reading_mode": "etude"})
    assert reading_modes.catalogue()["submode"] == "coach"  # mémorisé
    preferences.update_preferences({"reading_mode": "intensif"})
    assert reading_modes.catalogue()["modes"]["intensif"]["intensive"] is True
    with pytest.raises(ValueError):
        preferences.update_preferences({"reading_mode": "turbo"})  # un mode inconnu reste refusé


def test_a_session_records_its_mode_and_its_changes(fresh_db):
    from db.reading_modes import session_mode_log
    from services import preferences, reading_modes

    session_id = _session("lecture")
    preferences.update_preferences({"reading_mode": "etude"})
    reading_modes.record(session_id)
    reading_modes.record(session_id)  # même mode : pas de ligne de plus
    log = session_mode_log(session_id)
    assert log["mode"] == "etude"
    assert [mode for mode, _at in log["changes"]] == ["lecture", "etude"]


@pytest.mark.parametrize(
    "spans, total, weight, counts",
    [
        ([("lecture", 0)], 40, 0.25, False),
        ([("etude", 0)], 40, 1.0, True),
        ([("lecture", 0), ("etude", 30)], 40, (0.25 * 30 + 1.0 * 10) / 40, False),
        ([("lecture", 0), ("etude", 10)], 40, (0.25 * 10 + 1.0 * 30) / 40, True),
    ],
)
def test_a_session_weighs_by_the_time_spent_in_each_mode(fresh_db, spans, total, weight, counts):
    from services import reading_modes

    session_id = _session()
    _backdate(session_id, spans, total)
    got_weight, got_counts = reading_modes.session_weight(session_id)
    assert got_weight == pytest.approx(weight)
    assert got_counts is counts


@pytest.mark.skipif(not hasattr(__import__("time"), "tzset"), reason="fuseau réglable sous Unix seulement")
@pytest.mark.parametrize("zone", ["Europe/Paris", "America/New_York", "Asia/Tokyo"])
def test_the_weight_holds_in_any_time_zone_when_the_session_really_ends(fresh_db, monkeypatch, zone):
    """Le journal est en UTC, `end_session` écrit la fin à l'heure locale : le
    dernier tronçon ne prend ni ne perd le décalage horaire. 15 min d'Étude puis
    5 min de Lecture, fermée par le vrai `end_session`."""
    import time

    from db import get_connection
    from db.sessions import end_session
    from services import preferences, reading_modes

    # `monkeypatch.context()`, jamais `undo()` : la base de test passe aussi par monkeypatch.
    with monkeypatch.context() as zone_patch:
        zone_patch.setenv("TZ", zone)
        time.tzset()
        session_id = _session("etude")
        conn = get_connection()
        with conn:
            conn.execute(
                "UPDATE reading_mode_changes SET changed_at=datetime('now','-20 minutes') WHERE session_id=?",
                (session_id,),
            )
        preferences.update_preferences({"reading_mode": "lecture"})
        reading_modes.record(session_id)
        with conn:
            conn.execute(
                "UPDATE reading_mode_changes SET changed_at=datetime('now','-5 minutes') "
                "WHERE session_id=? AND mode='lecture'",
                (session_id,),
            )
        end_session(session_id, duration_s=1200)
        weight, counts = reading_modes.session_weight(session_id)
    time.tzset()
    assert weight == pytest.approx((1.0 * 15 + 0.25 * 5) / 20, abs=0.01)
    assert counts is True


def test_a_session_without_a_log_weighs_by_its_mode(fresh_db):
    from db import get_connection
    from services import reading_modes

    session_id = _session()
    conn = get_connection()
    with conn:
        conn.execute("DELETE FROM reading_mode_changes WHERE session_id=?", (session_id,))
    assert reading_modes.session_weight(session_id) == (1.0, True)  # une séance d'avant les modes


@pytest.mark.parametrize("mode_key, counted", [("lecture", False), ("etude", True)])
def test_a_reading_session_moves_the_profile_by_its_mode(fresh_db, mode_key, counted):
    from db import get_connection
    from db.metacog import ensure_profile
    from services import session

    session_id = _session(mode_key)
    _backdate(session_id, [(mode_key, 0)], 30)
    before = ensure_profile(1)
    gauges = {c: 90.0 for c in ("attention", "context_comprehension", "creativity", "retention", "curiosity", "meta_cognition")}
    session.nudge_metacog_profile(
        1, 0.9, [], {"success_rate": 0.9}, session_id=session_id,
        session_gauges=gauges, measures=10, measure_meta=False, refresh_analysis=False,
    )
    after = ensure_profile(1)
    assert (after["sessions_count"] - before["sessions_count"]) == (1 if counted else 0)
    alphas = [
        row["alpha"]
        for row in get_connection().execute("SELECT alpha FROM metacog_history WHERE session_id=?", (session_id,))
    ]
    from metacog.profile import compute_alpha
    from services.session import compute_confidence

    weight = settings.READING_MODES[mode_key].profile_weight
    expected = compute_alpha(int(before["sessions_count"] or 0)) * compute_confidence(10) * weight
    assert alphas and all(a == pytest.approx(expected) for a in alphas)
