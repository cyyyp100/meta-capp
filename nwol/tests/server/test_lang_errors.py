"""Les erreurs de langue deviennent des exercices, sans IA (lot G, G7).

L'erreur relevée par la correction d'un écrit (ou d'une production courte) est
gardée avec son détail, puis revient sans aucun appel au modèle : à la page
Quiz (matière = la langue) et dans les séances de reprise et de bilan. Clikoda
est joué par tests/lang_fakes.py.
"""
from __future__ import annotations

import pytest

import lang_fakes
from config import settings
from core import lang_errors as rules
from db import lang_exercises as store
from services import lang_errors, lang_games

LANG = "espagnol"


@pytest.fixture
def fake(monkeypatch):
    lang_fakes.install(monkeypatch)
    return lang_fakes


@pytest.fixture
def clock(monkeypatch):
    from datetime import date

    from services import lang_activity

    monkeypatch.setattr(lang_activity, "study_date", lambda dt=None: date(2026, 9, 21).isoformat())


WORDS = [("casa", "maison"), ("perro", "chien"), ("libro", "livre"), ("mesa", "table"), ("gato", "chat"),
         ("calle", "rue")]


def _write(client, text="Hoy estoy muy bien con mis amigos."):
    """Une séance zéro, puis un épisode dont l'expression écrite est corrigée
    (le faux Clikoda relève une erreur sur le premier mot : « Hoy » → « Hoy! »)."""
    client.post(f"/api/lang/{LANG}/onboarding", json={"interests": [], "has_studied": False})
    zero = client.post(f"/api/lang/{LANG}/run/start", json={}).json()
    client.post(f"/api/lang/run/{zero['run_id']}/complete", json={"end_reason": "fini"})
    run = client.post(f"/api/lang/{LANG}/run/start", json={}).json()
    client.post(f"/api/lang/run/{run['run_id']}/writing", json={"text": text})
    client.post(f"/api/lang/run/{run['run_id']}/complete", json={"end_reason": "fini"})
    from db.lang_db import get_or_create_lang_profile

    profile = get_or_create_lang_profile(1, LANG)
    _seed_lexicon(profile["id"])
    return profile


def _seed_lexicon(profile_id: int) -> None:
    """Des mots rencontrés (une lecture les inscrirait) : distracteurs et vocabulaire."""
    from db import get_connection
    from db.lang_episode_db import insert_lexeme

    for lemma, meaning in WORDS:
        insert_lexeme(profile_id, {"lemma": lemma, "form": lemma, "translation": meaning}, 1)
    conn = get_connection()
    with conn:
        conn.execute("UPDATE lang_lexicon SET episodes_seen = 1 WHERE profile_id=?", (profile_id,))


def _agreement_error(profile):
    lang_errors.record_errors(profile, LANG, [
        {"original": "es", "correction": "está", "error_type": "conjugaison", "explanation": "Un état : estar."},
    ], "Hola. Yo es contento hoy.", source="writing", source_id=None)


# ── Ce qu'est une erreur réutilisable (sortie du modèle : tout est borné) ───


def test_unusable_errors_are_skipped_and_kept_ones_are_bounded():
    assert rules.clean_error({"original": "x" * (settings.LANG_ERROR_MAX_CHARS + 1), "correction": "y"}, "t") is None
    assert rules.clean_error({"original": "Hola", "correction": "Hola"}, "Hola") is None
    assert rules.clean_error({"original": "", "correction": "a"}, "a") is None
    assert rules.clean_error("pas un objet", "t") is None
    kept = rules.clean_error({"original": "es", "correction": "está", "error_type": "<script>",
                              "explanation": "x" * 5000}, "Yo es contento.")
    assert kept["error_type"] == "" and len(kept["explanation"]) == settings.LANG_ERROR_EXPLANATION_MAX_CHARS
    legacy = rules.clean_error({"original": "es", "corrected": "está", "reason": "Un état."}, "Yo es.")
    assert (legacy["correction"], legacy["explanation"]) == ("está", "Un état.")


def test_the_sentence_is_the_one_holding_the_error_and_keeps_its_blank():
    assert rules.sentence_of("Hola. Yo es contento. Adiós.", "es contento") == "Yo es contento."
    long = "palabra " * 80 + "Yo es contento " + "otra " * 80
    sentence = rules.sentence_of(long, "es contento")
    assert len(sentence) <= settings.LANG_ERROR_SENTENCE_MAX_CHARS + 2  # les « … » de coupe
    assert "es contento" in sentence and rules.BLANK in rules.blanked(sentence, "es contento")


def test_the_blank_falls_on_the_whole_word():
    """Le passage fautif masqué est le mot entier, pas des lettres d'un autre mot ;
    sans mot entier (le chinois n'a pas d'espaces), la première occurrence."""
    assert rules.blanked("Mañana a las ocho.", "a") == f"Mañana {rules.BLANK} las ocho."
    assert rules.blanked("El es y es.", "es") == f"El {rules.BLANK} y es."
    assert rules.blanked("我是学生", "是") == f"我{rules.BLANK}学生"
    assert rules.blanked("Rien ici.", "es") == "Rien ici."


def test_the_sentence_holds_the_faulty_passage_as_a_whole_word():
    """« Hola. » contient un « a », mais le « a » fautif est celui de la phrase
    d'après : la phrase se choisit au mot entier d'abord."""
    text = "Hola. Mañana a las ocho vamos a cine."
    assert rules.sentence_of(text, "a") == "Mañana a las ocho vamos a cine."
    assert rules.sentence_of("我是学生。你好。", "好") == "你好。"  # sans espaces : telle quelle
    assert rules.whole_word_at("Hola.", "a") == -1


def test_an_error_whose_blank_would_fall_inside_a_word_is_not_served(client, fake, clock):
    """Gardée avant que la phrase se choisisse au mot entier, une erreur (« a »
    dans « Hola. ») n'est servie ni en séance ni à la page Quiz : son trou
    tomberait dans un autre mot."""
    profile = _write(client)
    store.upsert_error(profile["id"], LANG, original="a", correction="al", explanation="", sentence="Hola.",
                       error_type="", source="writing", source_id=None)
    _agreement_error(profile)
    served = [item["expected"] for item in lang_errors.error_items(profile["id"], seed=1, limit=10)]
    assert "está" in served and "al" not in served
    from services import lang_quiz

    questions = [c for c in lang_quiz.candidates(profile, LANG) if c["kind"] == "error_detection"]
    assert "está" in [q["answer"] for q in questions] and "al" not in [q["answer"] for q in questions]


# ── Enregistrement ───────────────────────────────────────────────────────────


def test_a_corrected_writing_becomes_exercises(client, fake, clock):
    profile = _write(client)
    errors = store.list_errors(profile["id"], limit=10)
    assert len(errors) == 1
    e = errors[0]
    assert (e["original"], e["correction"], e["source"]) == ("Hoy", "Hoy!", "writing")
    assert e["sentence"] == "Hoy estoy muy bien con mis amigos."
    assert e["explanation"] == "Il manque un point d'exclamation."
    from db.lang_db import get_lang_errors_for_revision

    assert get_lang_errors_for_revision(profile["id"])[0]["word"] == "Hoy"


def test_the_same_error_twice_is_one_item_seen_twice(client, fake, clock):
    profile = _write(client)
    lang_errors.record_errors(profile, LANG, [{"original": "Hoy", "correction": "Hoy!"}], "Hoy no.",
                              source="correction", source_id=None)
    errors = store.list_errors(profile["id"], limit=10)
    assert len(errors) == 1 and errors[0]["occurrences"] == 2 and errors[0]["source"] == "correction"


def test_a_short_production_feeds_the_exercises_without_doubling_weak_points(client, fake, clock, monkeypatch):
    from db.lang_db import get_lang_errors_for_revision
    from services import lang

    profile = _write(client)

    def correction(language, target, attempt, ok, err, **kwargs):
        ok({"verdict": "partial", "corrections": [
            {"original": "es", "corrected": "está", "error_type": "conjugaison", "reason": "Un état : estar."}],
            "feedback": "", "score": 0.5})

    monkeypatch.setattr(lang, "generate_lang_correction_async", correction)
    before = {w["word"]: w["count"] for w in get_lang_errors_for_revision(profile["id"], limit=50)}
    lang.correct_attempt(LANG, "Yo estoy contento.", "Yo es contento.")
    after = {w["word"]: w["count"] for w in get_lang_errors_for_revision(profile["id"], limit=50)}
    assert after.get("es") == before.get("es", 0) + 1  # une fois, pas deux
    item = next(e for e in store.list_errors(profile["id"], limit=10) if e["original"] == "es")
    assert (item["correction"], item["source"], item["sentence"]) == ("está", "correction", "Yo es contento.")


# ── Séances : reprise et bilan ───────────────────────────────────────────────


def test_error_games_join_the_jeux_step_and_are_graded(client, fake, clock):
    profile = _write(client)
    plan = {"steps": [{"key": "recap", "kind": "recap"}], "items": {}}
    lang_errors.add_error_games(plan, profile, run_seed=3)
    step = plan["steps"][-1]
    assert step["key"] == "jeux" and step["games"][0]["kind"] == "bonne_forme"
    item = step["games"][0]["items"][0]
    assert item["prompt"]["sentence"] == "____ estoy muy bien con mis amigos."
    assert sorted(item["options"]) == ["Hoy", "Hoy!"]
    assert plan["items"][item["ref"]]["step"] == "jeux"
    assert lang_games.grade(plan["items"][item["ref"]], "Hoy!") is True
    assert lang_games.grade(plan["items"][item["ref"]], "Hoy") is False
    # Une étape `jeux` déjà là reçoit une partie de plus, sans doublon de clé.
    plan2 = {"steps": [{"key": "jeux", "kind": "jeux", "games": [{"kind": "x"}]}], "items": {}}
    lang_errors.add_error_games(plan2, profile, run_seed=3)
    assert len(plan2["steps"]) == 1 and len(plan2["steps"][0]["games"]) == 2


def test_no_error_game_without_errors(client):
    plan = {"steps": [], "items": {}}
    lang_errors.add_error_games(plan, {"id": 999}, run_seed=1)
    assert plan["steps"] == []


@pytest.mark.parametrize("mode", ["reprise", "bilan"])
def test_reprise_and_bilan_bring_the_errors_back(client, fake, clock, mode):
    from services import lang_runs

    profile = _write(client)
    plan = lang_runs.build_plan(profile, LANG, mode, {"tier": "reprise"}, run_seed=5, absence_days=12)
    games = [g for s in plan["steps"] if s["kind"] == "jeux" for g in s.get("games", [])]
    assert any(g.get("source") == "errors" for g in games)
    kinds = [s["kind"] for s in plan["steps"]]
    # Avant les cartes ; la dernière étape reste celle qui clôt la séance (au
    # revoir, ou — reprise après une longue absence, sans sas — la dernière).
    assert kinds.index("jeux") < (kinds.index("cartes") if "cartes" in kinds else len(kinds))
    assert plan["steps"][-1]["essential"]


# ── Page Quiz : la langue a enfin des questions ──────────────────────────────


def test_a_punctuation_only_error_stays_out_of_the_quiz(client, fake, clock):
    from services import lang_quiz

    profile = _write(client)  # l'erreur simulée : « Hoy » → « Hoy! »
    assert not [c for c in lang_quiz.candidates(profile, LANG) if c["kind"] == "error_detection"]


def test_a_language_finally_has_quiz_questions(client, fake, clock):
    _agreement_error(_write(client))
    spanish = next(s for s in client.get("/api/quiz/subjects").json() if s["subject"] == LANG)
    assert spanish["count"] > 0
    quiz = client.get("/api/quiz/questions", params={"subject": LANG, "n": 10}).json()
    lang_questions = [q for q in quiz if q["id"] >= settings.LANG_QUIZ_ID_OFFSET]
    assert lang_questions and all(q["source"] == "lang" and q["category"] == LANG for q in lang_questions)
    error_q = next((q for q in lang_questions if "contento" in q["question"]), None)
    assert error_q is not None and error_q["question_type"] == "qcm"
    assert "Yo ____ contento hoy." in error_q["question"]
    assert len(error_q["choices"]) == 4 and {"es", "está"} <= set(error_q["choices"])


def test_language_answers_are_graded_from_the_server_copy(client, fake, clock):
    profile = _write(client)
    _agreement_error(profile)
    quiz = client.get("/api/quiz/questions", params={"subject": LANG, "n": 10}).json()
    q = next(q for q in quiz if "contento" in q["question"] and q["id"] >= settings.LANG_QUIZ_ID_OFFSET)
    # Le client prétend que la mauvaise forme est attendue : la copie du serveur fait foi.
    wrong = client.post("/api/quiz/evaluate", json={
        "question_id": q["id"], "question": q["question"], "user_answer": "es",
        "question_type": "qcm", "answer": "es", "choices": q["choices"],
    }).json()
    right = client.post("/api/quiz/evaluate", json={
        "question_id": q["id"], "question": q["question"], "user_answer": "está",
        "question_type": "qcm", "answer": "es", "choices": ["es", "x", "y", "z"],
    }).json()
    assert (wrong["verdict"], right["verdict"]) == ("incorrect", "correct")


def test_a_played_session_moves_the_error_in_the_queue(client, fake, clock):
    """Un QCM se corrige dans le navigateur : c'est la séance enregistrée, qui
    voit toutes les réponses, qui fait reculer une erreur réussie et revenir
    plus vite une erreur ratée."""
    profile = _write(client)
    _agreement_error(profile)
    quiz = client.get("/api/quiz/questions", params={"subject": LANG, "n": 10}).json()
    q = next(q for q in quiz if "contento" in q["question"] and q["id"] >= settings.LANG_QUIZ_ID_OFFSET)
    other = next(q for q in quiz if q["id"] < settings.LANG_QUIZ_ID_OFFSET or "contento" not in q["question"])

    def answer(question, verdict):
        return {"question_id": question["id"], "question": question["question"], "question_type": "qcm",
                "category": LANG, "source": question["source"], "user_answer": "x", "verdict": verdict}

    client.post("/api/quiz/session", json={"answers": [answer(q, "correct"), answer(q, "incorrect"),
                                                       answer(q, "incorrect"), answer(other, "correct")]})
    error = next(e for e in store.list_errors(profile["id"], limit=10) if e["original"] == "es")
    assert (error["quiz_served"], error["quiz_right"], error["quiz_wrong"]) == (3, 1, 2)
    assert store.list_errors(profile["id"], limit=1)[0]["id"] == error["id"]  # ratée : elle passe devant


def test_a_language_question_keeps_its_id(client, fake, clock):
    _agreement_error(_write(client))

    def ids():
        quiz = client.get("/api/quiz/questions", params={"subject": LANG, "n": 30}).json()
        return {q["id"] for q in quiz if q["id"] >= settings.LANG_QUIZ_ID_OFFSET}

    assert ids() and ids() == ids()


def test_lesson_points_become_form_and_ordering_questions(client, fake, clock, monkeypatch):
    from db.lang_episode_db import set_point_status
    from services import lang_point_lesson, lang_quiz

    profile = _write(client)
    _agreement_error(profile)
    set_point_status(profile["id"], "es.p1", "introduit", introduced_episode_n=1)
    lesson = {
        "forms": {"columns": ["", "estar"], "rows": [["yo", "estoy"], ["tú", "estás"], ["él", "está"],
                                                      ["nosotros", "estamos"]]},
        "examples": [{"text": "Hoy estoy muy cansado.", "translation": "Aujourd'hui je suis très fatigué."},
                     {"text": "Sí.", "translation": "Oui."}],
    }
    monkeypatch.setattr(lang_point_lesson, "lesson_for", lambda language, pid, lang: {"lesson": lesson})
    found = lang_quiz.candidates(profile, LANG)
    assert {"error_detection", "bonne_forme", "ordering", "vocab"} <= {c["kind"] for c in found}
    form = next(c for c in found if c["source_ref"] == "form:es.p1:0:1")
    assert form["answer"] == "estoy" and sorted(form["choices"]) == ["estamos", "estoy", "está", "estás"]
    order = next(c for c in found if c["kind"] == "ordering")
    assert order["choices"] == ["Hoy", "estoy", "muy", "cansado"]  # « Sí. » : trop court, écarté
    vocab = next(c for c in found if c["source_ref"] == "vocab:casa")
    assert vocab["answer"] == "maison" and len(vocab["choices"]) == 4


def test_a_malformed_lesson_is_skipped_not_the_whole_quiz(client, fake, clock, monkeypatch):
    """Une leçon de la base est écrite par le modèle : une case qui n'est pas du
    texte est passée, et les autres questions de la langue restent."""
    from db.lang_episode_db import set_point_status
    from services import lang_point_lesson, lang_quiz

    profile = _write(client)
    _agreement_error(profile)
    set_point_status(profile["id"], "es.p1", "introduit", introduced_episode_n=1)
    lesson = {"forms": {"columns": ["", {"x": 1}], "rows": [["yo", {"no": "texto"}], "fila", ["tú", None]]},
              "examples": ["pas un objet", {"text": 42}]}
    monkeypatch.setattr(lang_point_lesson, "lesson_for", lambda language, pid, lang: {"lesson": lesson})
    kinds = {c["kind"] for c in lang_quiz.candidates(profile, LANG)}
    assert {"error_detection", "vocab"} <= kinds and "bonne_forme" not in kinds


def test_many_errors_do_not_crowd_out_the_other_kinds(client, fake, clock, monkeypatch):
    from services import lang_quiz

    monkeypatch.setattr(lang_quiz, "LANG_QUIZ_POOL", 8)
    profile = _write(client)
    lang_errors.record_errors(profile, LANG, [
        {"original": f"palabra{i}", "correction": f"vocablo{i}"} for i in range(20)
    ], "texto", source="correction", source_id=None)
    found = lang_quiz.candidates(profile, LANG)
    assert len(found) == 8 and {"error_detection", "vocab"} <= {c["kind"] for c in found}


def test_ids_outside_the_language_range_are_not_language_questions(client):
    from services import lang_quiz

    for qid in (None, "x", settings.LANG_QUIZ_ID_OFFSET - 1, settings.LANG_QUIZ_ID_OFFSET + settings.LANG_QUIZ_ID_SPAN):
        assert lang_quiz.stored_question(qid) == {}
    assert lang_quiz.stored_question(settings.LANG_QUIZ_ID_OFFSET + 987654) == {}  # dans la plage, inconnue
