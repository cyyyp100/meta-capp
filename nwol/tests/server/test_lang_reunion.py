"""« Retrouvailles », le défi de vocabulaire du jour (lot J).

Chaque jour, par langue, quelques mots déjà croisés — du lexique, et au plus
LANG_REUNION_ERROR_WORDS erreurs — à retrouver depuis leur sens ou depuis la
phrase de l'erreur. Chaque essai manqué dévoile une lettre, le dernier le mot ;
la réponse d'un mot ouvert ne quitte jamais le serveur. Aucun appel au modèle.
"""
from __future__ import annotations

import json

import pytest

from config import settings
from services import lang_errors, lang_reunion

LANG = "espagnol"
# Autant de mots qu'un défi en prend : chacun est du jour.
WORDS = [("casa", "maison"), ("perro", "chien"), ("libro", "livre"), ("gato", "chat"), ("canción", "chanson"),
         ("árbol", "arbre")]
MORE = [("mesa", "table"), ("calle", "rue"), ("leche", "lait"), ("agua", "eau"), ("pan", "pain"), ("sol", "soleil")]
ANSWER = {meaning: word for word, meaning in WORDS + MORE}


@pytest.fixture
def day(monkeypatch):
    """Le jour d'étude, qu'un test fait avancer."""
    from services import lang_activity

    current = {"day": "2026-12-10"}
    monkeypatch.setattr(lang_activity, "study_date", lambda dt=None: current["day"])
    return current


def _profile(language: str = LANG) -> dict:
    from db.lang_db import get_or_create_lang_profile

    return get_or_create_lang_profile(1, language)


def _lexicon(profile_id: int, words, **extra) -> None:
    """Des mots rencontrés dans un épisode (une lecture les inscrirait ainsi)."""
    from db import get_connection
    from db.lang_episode_db import insert_lexeme

    for lemma, meaning in words:
        insert_lexeme(profile_id, {"lemma": lemma, "form": lemma, "translation": meaning, **extra}, 1)
    conn = get_connection()
    with conn:
        conn.execute("UPDATE lang_lexicon SET episodes_seen = 1 WHERE profile_id=?", (profile_id,))


def _start(client, language: str = LANG) -> dict:
    response = client.post(f"/api/lang/{language}/reunion")
    assert response.status_code == 200, response.text
    return response.json()


def _answer(client, reunion: dict, index: int, typed: str) -> dict:
    response = client.post(f"/api/lang/reunion/{reunion['id']}/answer", json={"index": index, "answer": typed})
    assert response.status_code == 200, response.text
    return response.json()


def _word(reunion: dict, hint: str) -> dict:
    return next(w for w in reunion["words"] if w.get("hint") == hint)


def _lexeme(profile_id: int, lemma: str) -> dict:
    from db.lang_episode_db import get_lexeme

    return get_lexeme(profile_id, lemma)


# ── Le défi du jour ──────────────────────────────────────────────────────────


def test_no_profile_or_too_few_words_means_no_challenge(client, day):
    assert client.get(f"/api/lang/{LANG}/reunion").json() == {
        "reunion": None, "playable": 0, "min_words": settings.LANG_REUNION_MIN_WORDS}
    assert client.post(f"/api/lang/{LANG}/reunion").status_code == 409
    _lexicon(_profile()["id"], WORDS[: settings.LANG_REUNION_MIN_WORDS - 1])
    today = client.get(f"/api/lang/{LANG}/reunion").json()
    assert (today["reunion"], today["playable"]) == (None, settings.LANG_REUNION_MIN_WORDS - 1)
    assert client.post(f"/api/lang/{LANG}/reunion").json()["detail"] == "few_words"
    from db import get_connection

    assert get_connection().execute("SELECT COUNT(*) FROM lang_reunions").fetchone()[0] == 0


def test_a_language_outside_the_serial_is_refused(client, day):
    assert client.get("/api/lang/klingon/reunion").status_code == 404
    assert client.post("/api/lang/klingon/reunion").status_code == 404


def test_the_challenge_of_the_day_never_shows_an_open_answer(client, day):
    _lexicon(_profile()["id"], WORDS)
    assert client.get(f"/api/lang/{LANG}/reunion").json()["playable"] == settings.LANG_REUNION_WORDS
    reunion = _start(client)
    assert (reunion["status"], reunion["found"], reunion["total"]) == ("playing", 0, settings.LANG_REUNION_WORDS)
    for word in reunion["words"]:
        assert word["state"] == "open" and word["shown"] == "" and word["tries"] == []
        assert word["attempts_left"] == settings.LANG_REUNION_ATTEMPTS
        assert word["size"] == len(ANSWER[word["hint"]]) and word["unit"] == "letters"
        assert "answer" not in word and "reveal" not in word
    sent = json.dumps(client.get(f"/api/lang/{LANG}/reunion").json(), ensure_ascii=False)
    for word in reunion["words"]:
        assert ANSWER[word["hint"]] not in sent


def test_one_challenge_a_day_the_same_all_day(client, day):
    _lexicon(_profile()["id"], WORDS + MORE)
    first = _start(client)
    assert _start(client)["id"] == first["id"]
    assert client.get(f"/api/lang/{LANG}/reunion").json()["reunion"]["id"] == first["id"]
    assert [w["hint"] for w in _start(client)["words"]] == [w["hint"] for w in first["words"]]


def test_each_miss_shows_one_more_letter_then_the_word(client, day):
    _lexicon(_profile()["id"], WORDS)
    reunion = _start(client)
    word = reunion["words"][0]
    answer = ANSWER[word["hint"]]
    out = _answer(client, reunion, 0, "zzz")
    assert out["outcome"] == "miss"
    shown = out["reunion"]["words"][0]
    assert (shown["shown"], shown["attempts_left"], shown["tries"]) == (answer[:1], 2, ["zzz"])
    shown = _answer(client, reunion, 0, "yyy")["reunion"]["words"][0]
    assert (shown["shown"], shown["attempts_left"]) == (answer[:2], 1)
    out = _answer(client, reunion, 0, "xxx")
    assert out["outcome"] == "lost"
    lost = out["reunion"]["words"][0]
    assert (lost["state"], lost["answer"]) == ("lost", answer)
    assert "shown" not in lost and "attempts_left" not in lost


def test_a_short_word_is_never_fully_shown_before_it_is_lost(client, day):
    _lexicon(_profile()["id"], [("yo", "je"), ("tu", "toi"), ("el", "lui")])
    reunion = _start(client)
    _answer(client, reunion, 0, "zz")
    shown = _answer(client, reunion, 0, "yy")["reunion"]["words"][0]
    assert len(shown["shown"]) == 1 and shown["attempts_left"] == 1


def test_found_ignores_case_and_the_punctuation_around(client, day):
    _lexicon(_profile()["id"], WORDS)
    reunion = _start(client)
    index = _word(reunion, "maison")["index"]
    out = _answer(client, reunion, index, "  ¿CASA?  ")
    assert out["outcome"] == "found"
    found = out["reunion"]["words"][index]
    assert (found["state"], found["answer"], found["found_as"]) == ("found", "casa", "")
    assert out["reunion"]["found"] == 1


def test_accents_alone_cost_nothing_but_still_count(client, day):
    _lexicon(_profile()["id"], WORDS)
    reunion = _start(client)
    word = _word(reunion, "chanson")
    out = _answer(client, reunion, word["index"], "cancion")
    assert out["outcome"] == "near"
    assert out["reunion"]["words"][word["index"]]["attempts_left"] == settings.LANG_REUNION_ATTEMPTS
    assert out["reunion"]["words"][word["index"]]["state"] == "open"
    assert _answer(client, reunion, word["index"], "canción")["outcome"] == "found"


def test_trying_the_same_word_twice_costs_one_attempt(client, day):
    _lexicon(_profile()["id"], WORDS)
    reunion = _start(client)
    assert _answer(client, reunion, 0, "nada")["outcome"] == "miss"
    out = _answer(client, reunion, 0, "Nada.")
    assert out["outcome"] == "repeat"
    assert out["reunion"]["words"][0]["attempts_left"] == settings.LANG_REUNION_ATTEMPTS - 1


def test_giving_up_shows_the_word_and_the_last_one_ends_the_day(client, day):
    _lexicon(_profile()["id"], WORDS)
    reunion = _start(client)
    for word in reunion["words"]:
        response = client.post(f"/api/lang/reunion/{reunion['id']}/pass", json={"index": word["index"]})
        assert response.json()["outcome"] == "lost"
    done = response.json()["reunion"]
    assert done["status"] == "done" and done["found"] == 0
    assert all(w["answer"] == ANSWER[w["hint"]] for w in done["words"])
    from db import get_connection

    row = get_connection().execute("SELECT status, finished_at FROM lang_reunions").fetchone()
    assert row["status"] == "done" and row["finished_at"]
    assert client.get(f"/api/lang/{LANG}/reunion").json()["reunion"]["status"] == "done"


def test_bad_requests_are_refused(client, day):
    _lexicon(_profile()["id"], WORDS)
    reunion = _start(client)
    url = f"/api/lang/reunion/{reunion['id']}"
    assert client.post(f"{url}/answer", json={"index": 0, "answer": "?!"}).json()["detail"] == "empty"
    assert client.post(f"{url}/answer", json={"index": 0, "answer": ""}).status_code == 422
    too_long = "a" * (settings.LANG_REUNION_ANSWER_MAX_CHARS * 4 + 1)
    assert client.post(f"{url}/answer", json={"index": 0, "answer": too_long}).status_code == 422
    assert client.post(f"{url}/answer", json={"index": settings.LANG_REUNION_WORDS, "answer": "a"}).status_code == 422
    assert client.post("/api/lang/reunion/999/answer", json={"index": 0, "answer": "casa"}).status_code == 404
    client.post(f"{url}/pass", json={"index": 0})
    assert client.post(f"{url}/answer", json={"index": 0, "answer": "casa"}).status_code == 409
    assert client.post(f"{url}/pass", json={"index": 0}).json()["detail"] == "resolved"


def test_a_long_answer_is_cut_not_refused(client, day):
    _lexicon(_profile()["id"], WORDS)
    reunion = _start(client)
    out = _answer(client, reunion, 0, "b" * (settings.LANG_REUNION_ANSWER_MAX_CHARS * 3))
    assert out["outcome"] == "miss"
    assert out["reunion"]["words"][0]["tries"] == ["b" * settings.LANG_REUNION_ANSWER_MAX_CHARS]


# ── Quels mots ───────────────────────────────────────────────────────────────


def test_a_word_of_the_same_meaning_is_right_too(client, day):
    _lexicon(_profile()["id"], [("ser", "être"), ("estar", "être"), ("casa", "maison"), ("perro", "chien")])
    reunion = _start(client)
    hints = [w["hint"] for w in reunion["words"]]
    assert hints.count("être") == 1  # jamais deux mots de même sens le même jour
    word = _word(reunion, "être")
    out = _answer(client, reunion, word["index"], "estar")
    assert out["outcome"] == "found"
    found = out["reunion"]["words"][word["index"]]
    assert found["answer"] in ("ser", "estar")
    assert found["found_as"] == ("" if found["answer"] == "estar" else "estar")


def test_only_real_words_with_a_real_hint_are_played(client, day):
    profile = _profile()
    _lexicon(profile["id"], [("casa", "maison"), ("perro", "chien"), ("libro", "livre")])
    _lexicon(profile["id"], [("Madrid", "Madrid")], pos="nom propre")
    _lexicon(profile["id"], [
        ("Henderson", "Henderson"), ("taxi", "un taxi"), ("Catch-22", "Catch-22"), ("hoy!", "aujourd'hui"),
        ("x", "une lettre"), ("a" * (settings.LANG_REUNION_MAX_LEN + 1), "trop long"), ("nada", ""),
    ])
    from db import get_connection

    def unseen(lemma: str) -> None:  # importé d'une carte, jamais rencontré dans un épisode
        conn = get_connection()
        with conn:
            conn.execute("UPDATE lang_lexicon SET episodes_seen = 0 WHERE lemma=?", (lemma,))

    unseen("libro")
    today = client.get(f"/api/lang/{LANG}/reunion").json()
    assert today["playable"] == 2
    _lexicon(profile["id"], [("mesa", "table")])
    unseen("libro")
    assert sorted(w["hint"] for w in _start(client)["words"]) == ["chien", "maison", "table"]


def test_a_verb_is_played_with_the_meaning_of_its_lemma(client, day):
    profile = _profile()
    _lexicon(profile["id"], [("casa", "maison"), ("perro", "chien")])
    from db.lang_episode_db import insert_lexeme

    # La forme rencontrée était conjuguée : c'est le lemme et SON sens qui se jouent.
    insert_lexeme(profile["id"], {"lemma": "callar", "form": "Cállate", "translation": "Tais-toi",
                                  "lemma_translation": "taire", "pos": "verbe"}, 1)
    # Un verbe sans le sens de son lemme : sa traduction dans le texte ne vaut pas pour lui.
    insert_lexeme(profile["id"], {"lemma": "deber", "form": "Debemos", "translation": "nous devons",
                                  "pos": "verbe"}, 1)
    from db import get_connection

    conn = get_connection()
    with conn:
        conn.execute("UPDATE lang_lexicon SET episodes_seen = 1")
    reunion = _start(client)
    assert sorted(w["hint"] for w in reunion["words"]) == ["chien", "maison", "taire"]
    assert _answer(client, reunion, _word(reunion, "taire")["index"], "callar")["outcome"] == "found"


def test_a_hint_written_by_the_model_is_bounded(client, day):
    profile = _profile()
    _lexicon(profile["id"], WORDS[:2] + [("mesa", "t" * 5000)])
    hints = [w["hint"] for w in _start(client)["words"]]
    assert max(len(h) for h in hints) == settings.LANG_REUNION_HINT_MAX_CHARS
    assert any(h.endswith("…") for h in hints)


def test_served_words_rest_before_coming_back(client, day):
    _lexicon(_profile()["id"], WORDS + MORE)
    first = {w["hint"] for w in _start(client)["words"]}
    day["day"] = "2026-12-11"
    second = {w["hint"] for w in _start(client)["words"]}
    assert len(second) == settings.LANG_REUNION_WORDS and not first & second
    day["day"] = "2026-12-12"
    assert client.get(f"/api/lang/{LANG}/reunion").json()["playable"] == 0
    assert client.post(f"/api/lang/{LANG}/reunion").status_code == 409
    day["day"] = "2026-12-25"  # 15 jours après le premier défi : ses mots reviennent
    assert {w["hint"] for w in _start(client)["words"]} == first


def test_words_still_being_learned_come_first(client, day):
    profile = _profile()
    _lexicon(profile["id"], WORDS + MORE)
    from db import get_connection

    conn = get_connection()
    with conn:
        conn.execute("UPDATE lang_lexicon SET acquired_at = datetime('now') WHERE lemma IN ('casa', 'perro')")
    hints = {w["hint"] for w in _start(client)["words"]}
    assert "maison" not in hints and "chien" not in hints


# ── Les erreurs de l'apprenant ───────────────────────────────────────────────


def _errors(profile: dict, errors: list[tuple[str, str, str]]) -> None:
    for original, correction, text in errors:
        lang_errors.record_errors(profile, LANG, [
            {"original": original, "correction": correction, "error_type": "conjugaison",
             "explanation": f"Il fallait « {correction} »."},
        ], text, source="writing", source_id=None)


def test_errors_come_back_with_their_sentence_and_their_explanation_after(client, day):
    profile = _profile()
    _lexicon(profile["id"], WORDS)
    _errors(profile, [("es", "está", "Hola. Yo es contento hoy."), ("a", "al", "Mañana a las ocho voy a cine.")])
    reunion = _start(client)
    errors = [w for w in reunion["words"] if w["kind"] == "error"]
    assert len(errors) == 2
    first = next(w for w in errors if w["wrote"] == "es")
    assert first["sentence"] == "Yo ____ contento hoy." and "hint" not in first
    assert "explanation" not in first and "answer" not in first  # l'explication donnerait la bonne forme
    second = next(w for w in errors if w["wrote"] == "a")
    assert second["sentence"] == "Mañana ____ las ocho voy a cine."  # le « a » fautif, pas celui de « Mañana »
    out = _answer(client, reunion, first["index"], "esta")
    assert out["outcome"] == "near"
    out = _answer(client, reunion, first["index"], "está")
    resolved = out["reunion"]["words"][first["index"]]
    assert (out["outcome"], resolved["answer"], resolved["explanation"]) == ("found", "está", "Il fallait « está ».")


def test_at_most_a_few_errors_a_day(client, day):
    profile = _profile()
    _lexicon(profile["id"], WORDS)
    _errors(profile, [("es", "está", "Yo es contento."), ("va", "fue", "Ayer va al cine."),
                      ("soy", "estoy", "Hoy soy cansado."), ("tiene", "tengo", "Yo tiene hambre.")])
    kinds = [w["kind"] for w in _start(client)["words"]]
    assert kinds.count("error") == settings.LANG_REUNION_ERROR_WORDS
    assert len(kinds) == settings.LANG_REUNION_WORDS


def test_an_error_whose_blank_would_fall_inside_a_word_stays_out(client, day):
    from db import lang_exercises

    profile = _profile()
    _lexicon(profile["id"], WORDS[:3])
    lang_exercises.upsert_error(profile["id"], LANG, original="a", correction="al", explanation="",
                                sentence="Hola.", error_type="", source="writing", source_id=None)
    assert all(w["kind"] == "lexicon" for w in _start(client)["words"])


def test_unplayable_errors_stay_out(client, day):
    profile = _profile()
    _lexicon(profile["id"], WORDS[:3])
    _errors(profile, [("Hoy", "Hoy!", "Hoy estoy bien."), ("hoy", "Hoy", "hoy estoy bien."),
                      ("es", "está bien 2", "Yo es contento."),
                      # Absent de son texte (une production courte que le modèle a reformulée) :
                      # sa phrase n'aurait pas de trou.
                      ("fue", "fui", "Ayer yo voy al cine.")])
    assert all(w["kind"] == "lexicon" for w in _start(client)["words"])


# ── Ce que le défi apprend au reste ──────────────────────────────────────────


def test_found_and_lost_words_feed_the_lexicon_and_the_error_queue(client, day):
    from db import lang_exercises

    profile = _profile()
    _lexicon(profile["id"], WORDS)
    _errors(profile, [("es", "está", "Yo es contento."), ("va", "fue", "Ayer va al cine.")])
    reunion = _start(client)
    lexicon_words = [w for w in reunion["words"] if w["kind"] == "lexicon"]
    found, lost = lexicon_words[0], lexicon_words[1]
    _answer(client, reunion, found["index"], ANSWER[found["hint"]])
    client.post(f"/api/lang/reunion/{reunion['id']}/pass", json={"index": lost["index"]})
    found_row, lost_row = _lexeme(profile["id"], ANSWER[found["hint"]]), _lexeme(profile["id"], ANSWER[lost["hint"]])
    assert (found_row["recognitions_ok"], found_row["recognitions_ko"]) == (1, 0)
    assert (lost_row["recognitions_ok"], lost_row["recognitions_ko"]) == (0, 1)
    errors = [w for w in reunion["words"] if w["kind"] == "error"]
    right = next(w for w in errors if w["wrote"] == "es")
    _answer(client, reunion, right["index"], "está")
    wrong = next(w for w in errors if w["wrote"] == "va")
    for typed in ("iba", "fui", "era"):
        _answer(client, reunion, wrong["index"], typed)
    rows = {e["original"]: e for e in lang_exercises.list_errors(profile["id"], limit=10)}
    assert (rows["es"]["quiz_right"], rows["es"]["quiz_wrong"]) == (1, 0)
    assert (rows["va"]["quiz_right"], rows["va"]["quiz_wrong"]) == (0, 1)
    # Un mot n'est compté qu'une fois, même si on insiste.
    client.post(f"/api/lang/reunion/{reunion['id']}/pass", json={"index": found["index"]})
    assert _lexeme(profile["id"], ANSWER[found["hint"]])["recognitions_ko"] == 0


# ── Un défi relu en base : entrée non fiable (sauvegarde restaurée) ──────────


def _store(reunion_id: int, words, progress="[]") -> None:
    from db import get_connection

    conn = get_connection()
    with conn:
        conn.execute("UPDATE lang_reunions SET words_json=?, progress_json=? WHERE id=?",
                     (words if isinstance(words, str) else json.dumps(words),
                      progress if isinstance(progress, str) else json.dumps(progress), reunion_id))


def test_an_unreadable_or_oversized_challenge_shows_nothing_and_breaks_nothing(client, day):
    _lexicon(_profile()["id"], WORDS)
    reunion = _start(client)
    oversized = json.dumps([{"kind": "lexicon", "source_id": 1, "answer": "casa", "reveal": "casa", "size": 4,
                             "hint": "x" * settings.LANG_REUNION_STORED_MAX_CHARS}])
    for raw in ("{illisible", '{"kind": "lexicon"}', oversized, "[1, null, \"casa\"]"):
        _store(reunion["id"], raw)
        today = client.get(f"/api/lang/{LANG}/reunion").json()["reunion"]
        assert (today["status"], today["words"], today["total"]) == ("done", [], 0)
        assert client.post(f"/api/lang/reunion/{reunion['id']}/answer",
                           json={"index": 0, "answer": "casa"}).status_code == 400


def test_a_tampered_challenge_is_bounded_word_by_word(client, day):
    profile = _profile()
    _lexicon(profile["id"], WORDS)
    reunion = _start(client)
    good = {"kind": "lexicon", "source_id": 1, "answer": "casa", "reveal": "casa", "size": 4, "hint": "maison"}
    huge = {**good, "hint": "m" * 5000, "accept": ["x" * 500] * 10, "pron": "p" * 900}
    _store(reunion["id"],
           [{"kind": "autre", "source_id": 1}, {**good, "source_id": "1"}, {**good, "size": 10 ** 9}, huge, good]
           + [good] * 20,
           [{"state": "open", "misses": 99, "tries": ["t" * 900] * 40}])
    view = client.get(f"/api/lang/{LANG}/reunion").json()["reunion"]
    assert view["total"] == 3  # les 6 premiers relus (LANG_REUNION_WORDS), trois tiennent debout
    first = view["words"][0]
    assert len(first["hint"]) == settings.LANG_REUNION_HINT_MAX_CHARS
    out = _answer(client, reunion, 0, "x" * 200)
    assert out["outcome"] == "miss"  # un synonyme démesuré n'est plus le même mot
    assert len(json.dumps(out["reunion"])) < settings.LANG_REUNION_STORED_MAX_CHARS


def test_a_tampered_progress_cannot_reopen_or_overshoot(client, day):
    _lexicon(_profile()["id"], WORDS)
    reunion = _start(client)
    from db import get_connection

    raw = get_connection().execute("SELECT words_json FROM lang_reunions").fetchone()["words_json"]
    _store(reunion["id"], raw, [{"state": "open", "misses": 99}, {"state": "gagné", "misses": -5}])
    view = client.get(f"/api/lang/{LANG}/reunion").json()["reunion"]
    assert view["words"][0]["state"] == "lost"
    assert (view["words"][1]["state"], view["words"][1]["attempts_left"]) == ("open", settings.LANG_REUNION_ATTEMPTS)


def test_a_tampered_word_cannot_touch_another_profile(client, day):
    profile = _profile()
    _lexicon(profile["id"], WORDS)
    other = _profile("anglais")
    _lexicon(other["id"], [("house", "maison")])
    victim = _lexeme(other["id"], "house")
    reunion = _start(client)
    _store(reunion["id"], [{"kind": "lexicon", "source_id": victim["id"], "answer": "casa", "reveal": "casa",
                            "size": 4, "hint": "maison"}])
    assert _answer(client, reunion, 0, "casa")["outcome"] == "found"
    after = _lexeme(other["id"], "house")
    assert (after["recognitions_ok"], after["recognitions_ko"]) == (0, 0)


# ── Les autres écritures ─────────────────────────────────────────────────────


def test_arabic_is_typed_without_short_vowels_and_reads_right_to_left(client, day):
    profile = _profile("arabe")
    from db import get_connection
    from db.lang_episode_db import insert_lexeme

    for bare, vocalized, meaning in (("كتاب", "كِتَابٌ", "livre"), ("بيت", "بَيْتٌ", "maison"),
                                     ("قلم", "قَلَمٌ", "stylo")):
        insert_lexeme(profile["id"], {"lemma": bare, "form": vocalized, "vocalized": vocalized,
                                      "translation": meaning, "pron": "kitābun"}, 1)
    conn = get_connection()
    with conn:
        conn.execute("UPDATE lang_lexicon SET episodes_seen = 1")
    reunion = _start(client, "arabe")
    assert reunion["rtl"] is True and reunion["family"] == "arabe"
    book = _word(reunion, "livre")
    assert book["size"] == 4
    out = _answer(client, reunion, book["index"], "دفتر")
    assert out["reunion"]["words"][book["index"]]["shown"] == "ك"
    out = _answer(client, reunion, book["index"], "كتاب")
    assert out["outcome"] == "found"
    assert out["reunion"]["words"][book["index"]]["answer"] == "كِتَابٌ"


def test_mandarin_takes_the_characters_or_the_pinyin(client, day):
    from services import lang_mandarin

    if not lang_mandarin.PINYIN_AVAILABLE:
        pytest.skip("pypinyin absent : le mandarin est fermé (V17)")
    profile = _profile("mandarin")
    _lexicon(profile["id"], [("朋友", "ami"), ("老师", "professeur"), ("学生", "élève")])
    reunion = _start(client, "mandarin")
    friend = _word(reunion, "ami")
    assert (friend["size"], friend["unit"]) == (2, "characters")
    out = _answer(client, reunion, friend["index"], "laoshi")
    assert out["reunion"]["words"][friend["index"]]["shown"] == "p"
    assert _answer(client, reunion, friend["index"], "péngyǒu")["outcome"] == "found"
    teacher = _word(reunion, "professeur")
    assert _answer(client, reunion, teacher["index"], "老师")["outcome"] == "found"
    student = _word(reunion, "élève")
    out = _answer(client, reunion, student["index"], "xue2sheng")
    assert out["outcome"] == "found"
    assert out["reunion"]["words"][student["index"]]["pron"] == "xué shēng"


def test_the_service_never_calls_the_model(client, day, monkeypatch):
    from llm import ollama_client

    def forbidden(*args, **kwargs):  # pragma: no cover - échoue si appelé
        raise AssertionError("Retrouvailles n'appelle jamais le modèle")

    monkeypatch.setattr(ollama_client, "generate_async", forbidden, raising=False)
    monkeypatch.setattr(ollama_client, "generate_sync", forbidden, raising=False)
    _lexicon(_profile()["id"], WORDS)
    reunion = _start(client)
    _answer(client, reunion, 0, "nada")
    client.post(f"/api/lang/reunion/{reunion['id']}/pass", json={"index": 1})
    assert lang_reunion.today(LANG)["reunion"]["id"] == reunion["id"]
