"""Le mode Intensif (lot G) : unités validées une à une.

Une page n'est validée qu'à son passage en Intensif ; le lecteur reprend à la
première unité non validée ; « Je bloque » valide la page en marquant l'unité
« à revoir » ; un PDF remplacé ne perd que les pages dont le texte a changé.
"""
import pytest

from config import settings

PARAGRAPHS = [
    "\n".join(["La photosynthese transforme l'energie lumineuse en energie chimique."] * 3),
    "\n".join(["Les chloroplastes contiennent la chlorophylle qui capte la lumiere."] * 3),
]
# Une page de deux unités : deux paragraphes de trois lignes, séparés d'un blanc.
TWO_UNITS = "\n".join([PARAGRAPHS[0], "", "", PARAGRAPHS[1]])


def _doc(tmp_path, make_pdf, pages=None, name="intensif.pdf"):
    from db.documents import upsert_document

    pages = pages if pages is not None else [TWO_UNITS] * 3
    path = make_pdf(tmp_path / name, pages)
    return upsert_document(path, name, len(pages), "pdfium_scroll", False), path


@pytest.fixture
def intensive_mode(monkeypatch):
    """Le mode Intensif réglé (il reste caché aux préférences jusqu'à G9)."""
    from services import reading_modes

    mode = settings.READING_MODES["intensif"]
    monkeypatch.setattr(reading_modes, "current", lambda: mode)
    return mode


def test_the_reader_resumes_at_the_first_unit_not_validated(client, tmp_path, make_pdf):
    from services import intensive

    doc_id, _path = _doc(tmp_path, make_pdf)
    state = intensive.state(doc_id)
    assert state["current"]["page"] == 1 and state["current"]["rank"] == 1
    assert state["unlocked_until"] == 1
    units = intensive.page_units(doc_id, 1)
    for unit in units:
        state = intensive.validate(doc_id, 1, unit["rank"])
    assert state["current"]["page"] == 2 and state["pages_validated"] == 1
    assert state["unlocked_until"] == 2


def test_stuck_units_are_marked_for_review_and_validate_their_page(client, tmp_path, make_pdf):
    from services import intensive

    doc_id, _path = _doc(tmp_path, make_pdf)
    for unit in intensive.page_units(doc_id, 1):
        state = intensive.validate(doc_id, 1, unit["rank"], "review")
    assert state["current"]["page"] == 2
    assert state["review"] and all(item["page"] == 1 for item in state["review"])
    intensive.validate(doc_id, 1, 1, "valid")
    intensive.validate(doc_id, 1, 1, "review")  # une unité validée ne redescend pas
    assert all(item["rank"] != 1 for item in intensive.state(doc_id)["review"])


def test_starting_at_a_chapter_moves_the_resume_point(client, tmp_path, make_pdf):
    from services import intensive

    doc_id, _path = _doc(tmp_path, make_pdf)
    assert intensive.set_start(doc_id, 3)["current"]["page"] == 3
    assert intensive.set_start(doc_id, 99)["start_page"] == 3  # borné au document


def test_a_scanned_page_is_passed_freely(client, tmp_path, make_pdf):
    from services import intensive

    doc_id, _path = _doc(tmp_path, make_pdf, pages=["", TWO_UNITS])
    assert intensive.page_units(doc_id, 1) == []
    assert intensive.state(doc_id)["current"]["page"] == 2


def test_a_replaced_pdf_only_loses_its_changed_pages(client, tmp_path, make_pdf):
    from db.documents import upsert_document
    from services import intensive, library
    from services.relink import file_digest

    doc_id, path = _doc(tmp_path, make_pdf)
    for page in (1, 2):
        for unit in intensive.page_units(doc_id, page):
            intensive.validate(doc_id, page, unit["rank"])
    # Le fichier est remplacé : la page 2 change, la page 1 reste.
    texts = [TWO_UNITS,
             "Un tout autre texte sur une autre notion de biologie cellulaire. " * 4,
             "\n".join(PARAGRAPHS)]
    make_pdf(tmp_path / "intensif.pdf", texts)
    upsert_document(path, "intensif.pdf", 3, "pdfium_scroll", False, content_hash=file_digest(path))
    library.forget_all_page_texts()
    state = intensive.state(doc_id)
    assert state["current"]["page"] == 2  # la page 1 reste validée, la 2 ne l'est plus


def test_page_questions_are_validated_like_any_model_output():
    from llm.schema_json import parse_intensive_questions

    raw = {"questions": [
        {"unit": 1, "question_type": "qcm", "question": "Que capte la chlorophylle ?",
         "choices": ["La lumière", "L'eau", "Le sel"], "expected_answer": "La lumière",
         "explanation": "Elle capte la lumière du soleil.", "flashcard": None},
        {"unit": 2, "question_type": "qcm", "question": "Où ?", "choices": ["La racine", "La tige", "Le fruit"],
         "expected_answer": "Dans la cellule", "explanation": "x"},  # bonne réponse hors des choix
        {"unit": 3, "question_type": "open", "question": "Pourquoi ?", "expected_answer": "Parce que."},
        {"unit": 4, "question_type": "open", "question": "Et ensuite ?", "expected_answer": "Ceci."},  # 2e ouverte
        {"unit": 1, "question_type": "open", "question": "Doublon", "expected_answer": "x"},
        # Un rang qu'aucune page n'a (au plus INTENSIVE_UNITS_PER_PAGE_MAX unités).
        {"unit": settings.INTENSIVE_UNITS_PER_PAGE_MAX + 1, "question_type": "qcm", "question": "Hors page ?",
         "choices": ["Un", "Deux", "Trois"], "expected_answer": "Un", "explanation": "x"},
    ]}
    questions = parse_intensive_questions(raw)
    assert set(questions) == {1, 3}
    assert questions[1]["explanation"] and questions[3]["choices"] == []


def test_hostile_page_questions_are_bounded_by_named_settings(monkeypatch):
    """Relecture de G : les bornes étaient des 1000 en dur, et un choix de QCM
    n'en avait aucune (gardé et affiché tel quel)."""
    from llm.schema_json import parse_intensive_questions

    monkeypatch.setattr(settings, "INTENSIVE_QUESTION_MAX_CHARS", 40)
    monkeypatch.setattr(settings, "INTENSIVE_CHOICE_MAX_CHARS", 12)
    qcm = {"question_type": "qcm", "question": "Que capte la chlorophylle ?",
           "choices": ["La lumière", "L'eau", "Le sel"], "expected_answer": "La lumière", "explanation": "x"}
    raw = {"questions": [
        {"unit": 1, **qcm},
        {"unit": 2, **qcm, "choices": ["La lumière", "L'eau", "Le sel" + " très long" * 50]},
        {"unit": 3, **qcm, "question": "Q" * 41 + " ?"},
        {"unit": 4, "question_type": "open", "question": "Pourquoi ?", "expected_answer": "R" * 41},
    ]}
    assert set(parse_intensive_questions(raw)) == {1}


def test_the_fallback_question_is_a_cloze_qcm_without_the_model():
    from core.answers import resolve_expected_choice
    from services import intensive

    text = "La chlorophylle des chloroplastes capte l'energie lumineuse pour fabriquer du glucose."
    question = intensive.fallback_question(text, [text, "Les mitochondries respirent et produisent de l'energie chimique."])
    assert question["question_type"] == "qcm" and question["fallback"]
    assert "____" in question["question"]
    assert resolve_expected_choice(question["expected_answer"], question["choices"])
    assert question["explanation"]


def test_a_unit_question_comes_from_the_page_call_or_the_fallback(client, tmp_path, make_pdf):
    from services import intensive

    doc_id, _path = _doc(tmp_path, make_pdf)
    calls: list = []

    def generator(context, ok, err, model=""):
        calls.append(context)
        ok({1: {"question_type": "qcm", "question": "Q ?", "choices": ["a", "b", "c"], "expected_answer": "a",
                "explanation": "Parce que.", "flashcard": None}})

    got: list = []
    intensive.forget()
    intensive.unit_question(doc_id, 1, 1, got.append, generator=generator)
    intensive.unit_question(doc_id, 1, 2, got.append, generator=generator)
    assert len(calls) == 1  # un seul appel pour toute la page
    assert got[0]["question"] == "Q ?" and got[0]["intensive"] == {"page": 1, "rank": 1}
    assert got[1]["fallback"]  # l'unité 2 n'a pas eu de question : secours


def test_the_reader_validates_units_and_offers_to_skip(client, tmp_path, make_pdf, intensive_mode, monkeypatch):
    from services import intensive

    doc_id, _path = _doc(tmp_path, make_pdf)
    question = {"question_type": "qcm", "question": "Que capte la chlorophylle ?",
                "choices": ["La lumière", "L'eau", "Le sel"], "expected_answer": "La lumière",
                "explanation": "Elle capte la lumière.", "flashcard": None}
    monkeypatch.setattr(intensive, "unit_question",
                        lambda d, p, r, ok, generator=None: ok({**question, "intensive": {"page": p, "rank": r}}))
    monkeypatch.setattr(intensive, "prepare_page", lambda *a, **k: None)

    def receive(ws, wanted):
        for _ in range(20):
            event = ws.receive_json()
            if event.get("type") == wanted:
                return event
        raise AssertionError(wanted)

    with client.websocket_connect(f"/api/reader/{doc_id}/stream") as ws:
        ws.send_json({"type": "intensive_question", "page": 1, "rank": 1})
        receive(ws, "qa_question")
        ws.send_json({"type": "qa_answer", "question": question["question"], "answer": "La lumière", "page": 1})
        progress = receive(ws, "intensive_progress")
        assert progress["status"] == "valid" and progress["state"]["current"] == {"page": 1, "rank": 2, "units": progress["state"]["current"]["units"]}
        ws.send_json({"type": "intensive_question", "page": 1, "rank": 2})
        receive(ws, "qa_question")
        for attempt in (1, 2):
            ws.send_json({"type": "qa_answer", "question": question["question"], "answer": "L'eau", "page": 1})
            progress = receive(ws, "intensive_progress")
            assert progress["attempts"] == attempt and progress["can_skip"] is (attempt >= settings.INTENSIVE_STUCK_AFTER)
        ws.send_json({"type": "intensive_stuck"})
        progress = receive(ws, "intensive_progress")
        assert progress["status"] == "review"
    assert {"page": 1, "rank": 2} in intensive.state(doc_id)["review"]


@pytest.mark.parametrize("fails", [False, True])
def test_a_unit_is_validated_off_the_event_loop_and_never_claimed_if_unsaved(
    client, tmp_path, make_pdf, intensive_mode, monkeypatch, fails
):
    """Un QCM se corrige sur place, dans la boucle asyncio : la validation (qui
    lit le PDF et peut attendre PDFium) en sort. Et une validation qui n'a rien
    écrit n'est pas annoncée « validée »."""
    import asyncio

    from services import intensive

    doc_id, _path = _doc(tmp_path, make_pdf)
    question = {"question_type": "qcm", "question": "Que capte la chlorophylle ?",
                "choices": ["La lumière", "L'eau", "Le sel"], "expected_answer": "La lumière",
                "explanation": "Elle capte la lumière.", "flashcard": None}
    monkeypatch.setattr(intensive, "unit_question",
                        lambda d, p, r, ok, generator=None: ok({**question, "intensive": {"page": p, "rank": r}}))
    monkeypatch.setattr(intensive, "prepare_page", lambda *a, **k: None)
    on_loop: list = []
    real_validate = intensive.validate

    def validate(*args):
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        if fails:
            raise RuntimeError("PDFium occupé")
        return real_validate(*args)

    monkeypatch.setattr(intensive, "validate", validate)

    def receive(ws, wanted):
        for _ in range(20):
            event = ws.receive_json()
            if event.get("type") == wanted:
                return event
        raise AssertionError(wanted)

    with client.websocket_connect(f"/api/reader/{doc_id}/stream") as ws:
        ws.send_json({"type": "intensive_question", "page": 1, "rank": 1})
        receive(ws, "qa_question")
        ws.send_json({"type": "qa_answer", "question": question["question"], "answer": "La lumière", "page": 1})
        progress = receive(ws, "intensive_progress")
    assert on_loop == [False]
    if fails:
        assert progress.get("error") is True and "status" not in progress
    else:
        assert progress["status"] == "valid"


def test_intensive_routes(client, tmp_path, make_pdf):
    doc_id, _path = _doc(tmp_path, make_pdf)
    state = client.get(f"/api/intensive/{doc_id}").json()
    assert state["current"]["page"] == 1
    units = client.get(f"/api/intensive/{doc_id}/page/1/units").json()["units"]
    assert units and all(u["status"] is None and len(u["rect"]) == 4 for u in units)
    assert client.post(f"/api/intensive/{doc_id}/start", json={"page": 2}).json()["current"]["page"] == 2
    assert client.get("/api/intensive/999999").status_code == 404


def test_session_caps_keep_the_data_fair(client, tmp_path, make_pdf, intensive_mode, monkeypatch):
    """G6 : au-delà du plafond, une réponse valide toujours son unité mais ne
    fait plus bouger les jauges ; les cartes d'office ont leur plafond aussi."""
    from dataclasses import replace

    from db.flashcards import get_flashcards
    from services import assistant, intensive, reading_modes, session

    capped = replace(intensive_mode, gauge_answers_max=1, auto_cards_max=1)
    monkeypatch.setattr(reading_modes, "current", lambda: capped)
    doc_id, _path = _doc(tmp_path, make_pdf)
    monkeypatch.setattr(intensive, "prepare_page", lambda *a, **k: None)
    monkeypatch.setattr(intensive, "unit_question",
                        lambda d, p, r, ok, generator=None: ok({"question_type": "open", "question": f"Q{r} ?", "choices": [],
                                                                "expected_answer": "x", "intensive": {"page": p, "rank": r}}))
    cards = iter(range(10))
    monkeypatch.setattr(
        assistant, "evaluate_page_answer",
        lambda d, p, q, a, ok, err, **kw: ok({"verdict": "correct", "feedback": "Oui.",
                                              "metacog_signals": {"context_comprehension": 2.0},
                                              "flashcard": {"front": f"Recto {next(cards)} ?", "back": "Verso.", "tags": [], "difficulty": 2}}),
    )
    applied: list = []
    real_apply = session.LiveGauges.apply
    monkeypatch.setattr(session.LiveGauges, "apply", lambda self, ev, **kw: applied.append(1) or real_apply(self, ev, **kw))

    def receive(ws, wanted):
        for _ in range(20):
            event = ws.receive_json()
            if event.get("type") == wanted:
                return event
        raise AssertionError(wanted)

    with client.websocket_connect(f"/api/reader/{doc_id}/stream") as ws:
        for rank in (1, 2):
            ws.send_json({"type": "intensive_question", "page": 1, "rank": rank})
            receive(ws, "qa_question")
            ws.send_json({"type": "qa_answer", "question": f"Q{rank} ?", "answer": "x", "page": 1})
            assert receive(ws, "intensive_progress")["status"] == "valid"
    assert len(applied) == 1
    assert len([c for c in get_flashcards(document_id=doc_id) if c["source"] == "auto"]) == 1


# ── Bornes et attentes (relecture du lot G) ─────────────────────────────────

QUESTION = {"question_type": "qcm", "question": "Que capte la chlorophylle ?",
            "choices": ["La lumière", "L'eau", "Le sel"], "expected_answer": "La lumière",
            "explanation": "Elle capte la lumière.", "flashcard": None}


def _receive(ws, wanted):
    for _ in range(20):
        event = ws.receive_json()
        if event.get("type") == wanted:
            return event
    raise AssertionError(wanted)


def test_a_question_asked_while_its_page_is_prepared_is_served_at_the_end(client, tmp_path, make_pdf):
    """La page N+1 se prépare en fond pendant qu'on lit la page N. La question
    demandée avant la fin de cette préparation n'était jamais servie (et
    Clikoda restait « occupée » toute la séance) : elle arrive à sa fin, sans
    second appel au modèle."""
    from services import intensive

    doc_id, _path = _doc(tmp_path, make_pdf)
    intensive.forget()
    pending: list = []

    def slow_generator(context, ok, err, model=""):
        pending.append(ok)  # le modèle n'a pas encore répondu

    assert intensive.prepare_page(doc_id, 2, generator=slow_generator, background=True)
    got: list = []
    intensive.unit_question(doc_id, 2, 1, got.append, generator=slow_generator)
    assert got == [] and len(pending) == 1
    pending[0]({1: {**QUESTION}})
    assert len(got) == 1 and got[0]["question"] == QUESTION["question"]
    assert got[0]["intensive"] == {"page": 2, "rank": 1}
    pending[0]({})  # un rappel en double ne sert pas deux fois
    assert len(got) == 1


def test_the_background_preparation_is_its_own_queue_task(client, tmp_path, make_pdf, monkeypatch):
    """La préparation en fond part sous `intensive_prefetch` (suspendue en
    économe par la file), la question attendue sous `intensive_questions`."""
    from llm import ollama_client
    from services import intensive

    labels: list = []
    def run(label, prompt, parser, ok, err, model=""):
        labels.append(label)
        ok({})  # la page ne reste pas « en cours » pour les tests suivants

    monkeypatch.setattr(ollama_client, "_run_json_async", run)
    doc_id, _path = _doc(tmp_path, make_pdf, pages=[TWO_UNITS] * 2)
    intensive.forget()
    intensive.prepare_page(doc_id, 1)
    intensive.prepare_page(doc_id, 2, background=False)
    assert labels == ["intensive_prefetch", "intensive_questions"]
    assert "intensive_prefetch" in settings.OLLAMA_BACKGROUND_TASKS
    assert settings.OLLAMA_TASK_OPTIONS["intensive_prefetch"] == settings.OLLAMA_TASK_OPTIONS["intensive_questions"]


def test_economy_mode_prepares_nothing_in_the_background(client, tmp_path, make_pdf, monkeypatch):
    """Mode économe : aucune préparation en fond (ouverture, page suivante) ne
    passe devant la question de l'élève ; celle qu'on attend se prépare
    toujours, au premier plan."""
    from services import intensive, llm_models

    monkeypatch.setattr(llm_models, "economy", lambda: True)
    doc_id, _path = _doc(tmp_path, make_pdf)
    intensive.forget()
    calls: list = []

    def generator(context, ok, err, model=""):
        calls.append(1)
        ok({1: {**QUESTION}})

    assert intensive.prepare_page(doc_id, 1, generator=generator) is False
    assert calls == []
    got: list = []
    intensive.unit_question(doc_id, 1, 1, got.append, generator=generator)
    assert calls == [1] and got and got[0]["question"] == QUESTION["question"]


def test_background_preparations_are_bounded(client, tmp_path, make_pdf, monkeypatch):
    """Entrée hostile : un client qui demande les questions de page en page ne
    remplit pas la file du modèle — au plus INTENSIVE_PREPARE_PENDING_MAX pages
    en fond. La question qu'on attend, elle, se prépare toujours."""
    from services import intensive

    monkeypatch.setattr(intensive, "INTENSIVE_PREPARE_PENDING_MAX", 2)
    doc_id, _path = _doc(tmp_path, make_pdf, pages=[TWO_UNITS] * 5)
    intensive.forget()
    pending: list = []

    def slow_generator(context, ok, err, model=""):
        pending.append(ok)

    try:
        started = [intensive.prepare_page(doc_id, page, generator=slow_generator) for page in (1, 2, 3, 4)]
        assert started == [True, True, False, False] and len(pending) == 2
        got: list = []
        intensive.unit_question(doc_id, 4, 1, got.append, generator=lambda c, ok, err, model="": ok({}))
        assert len(got) == 1 and got[0]["fallback"]
    finally:
        for ok in pending:
            ok({})


def test_a_preparation_that_cannot_start_still_answers(client, tmp_path, make_pdf):
    """Un appel qui lève avant d'enfiler : la question de secours est servie,
    et la page ne reste pas « en cours » pour toujours."""
    from services import intensive

    doc_id, _path = _doc(tmp_path, make_pdf)
    intensive.forget()

    def broken(context, ok, err, model=""):
        raise RuntimeError("file du modèle indisponible")

    got: list = []
    intensive.unit_question(doc_id, 1, 1, got.append, generator=broken)
    assert len(got) == 1 and got[0]["fallback"]
    intensive.forget()
    calls: list = []
    assert intensive.prepare_page(doc_id, 1, generator=lambda c, ok, err, model="": (calls.append(1), ok({})))
    assert calls == [1]


def test_a_long_run_of_pages_without_text_is_scanned_in_steps(client, tmp_path, make_pdf, monkeypatch):
    """Entrée hostile : une longue suite de pages sans texte (scans). `state`
    en découpe au plus INTENSIVE_SCAN_PAGES_MAX par appel et dit que la
    recherche continue ; l'appel suivant reprend où le précédent s'est arrêté."""
    from services import intensive

    monkeypatch.setattr(intensive, "INTENSIVE_SCAN_PAGES_MAX", 4)
    doc_id, _path = _doc(tmp_path, make_pdf, pages=[""] * 10 + [TWO_UNITS])
    reads: list = []
    real = intensive.page_units
    monkeypatch.setattr(intensive, "page_units", lambda d, p, **k: (reads.append(p), real(d, p, **k))[1])
    first = intensive.state(doc_id)
    assert first["searching"] and first["current"] is None and len(reads) == 4
    assert not first["empty"]
    second = intensive.state(doc_id)
    assert second["searching"] and len(reads) == 8
    third = intensive.state(doc_id)
    assert not third["searching"] and third["current"]["page"] == 11 and len(reads) == 11

    scan_id, _scan = _doc(tmp_path, make_pdf, pages=["", ""], name="scan.pdf")
    empty = intensive.state(scan_id)
    assert empty["empty"] and empty["current"] is None and not empty["searching"]


def test_the_reader_reads_units_off_the_event_loop(client, tmp_path, make_pdf, intensive_mode, monkeypatch):
    """Les unités se relisent dans le PDF (verrou PDFium) : la question d'une
    unité se prépare hors de la boucle asyncio, sa page est bornée au
    document, et un échec revient au client au lieu de laisser Clikoda
    « occupée »."""
    import asyncio

    from services import intensive

    doc_id, _path = _doc(tmp_path, make_pdf)
    seen: dict = {}

    def fake_unit_question(d, p, r, ok, generator=None):
        try:
            asyncio.get_running_loop()
            seen["in_loop"] = True
        except RuntimeError:
            seen["in_loop"] = False
        seen["page"] = p
        if r == 2:
            raise intensive.IntensiveError("unit")
        ok({**QUESTION, "intensive": {"page": p, "rank": r}})

    monkeypatch.setattr(intensive, "unit_question", fake_unit_question)
    monkeypatch.setattr(intensive, "prepare_page", lambda *a, **k: False)
    with client.websocket_connect(f"/api/reader/{doc_id}/stream") as ws:
        ws.send_json({"type": "intensive_question", "page": 99, "rank": 1})
        _receive(ws, "qa_question")
        assert seen == {"in_loop": False, "page": 3}
        ws.send_json({"type": "intensive_question", "page": 1, "rank": 2})
        assert _receive(ws, "error")["message"]
        ws.send_json({"type": "intensive_question", "page": 1, "rank": 1})
        _receive(ws, "qa_question")


def test_the_resume_page_is_prepared_as_the_reader_opens(client, tmp_path, make_pdf, intensive_mode, monkeypatch):
    """G8 : la page où l'on reprend se prépare dès l'ouverture du lecteur (pendant
    le sas), pas à la première question — qui attendait alors tout un appel au
    modèle. Hors Intensif, rien ne se prépare."""
    import time

    from services import intensive, reading_modes

    doc_id, _path = _doc(tmp_path, make_pdf)
    intensive.set_start(doc_id, 2)
    prepared: list = []
    monkeypatch.setattr(intensive, "prepare_page", lambda d, p, **k: prepared.append((d, p)) or True)
    with client.websocket_connect(f"/api/reader/{doc_id}/stream"):
        deadline = time.monotonic() + 3
        while not prepared and time.monotonic() < deadline:
            time.sleep(0.02)
    assert prepared == [(doc_id, 2)]

    prepared.clear()
    monkeypatch.setattr(reading_modes, "current", lambda: settings.READING_MODES["etude"])
    with client.websocket_connect(f"/api/reader/{doc_id}/stream") as ws:
        ws.send_json({"type": "viewport", "page": 1})
        time.sleep(0.2)
    assert prepared == []


def test_a_closed_question_does_not_wait_for_a_slow_page(client, tmp_path, make_pdf):
    """G8 : une page de questions prend une à trois minutes à un modèle local.
    Sa page pas prête, la question attend au plus INTENSIVE_QUESTION_WAIT_S puis
    reçoit la question de secours (QCM à trous) ; les questions du modèle,
    arrivées ensuite, servent les unités suivantes — sans servir deux fois la
    première, ni rappeler le modèle."""
    import time

    from services import intensive

    doc_id, _path = _doc(tmp_path, make_pdf)
    intensive.forget()
    pending: list = []

    def slow(context, ok, err, model=""):
        pending.append(ok)

    got: list = []
    intensive.unit_question(doc_id, 3, 1, got.append, generator=slow, wait_s=0.05)
    deadline = time.monotonic() + 2
    while not got and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(got) == 1 and got[0]["fallback"] and got[0]["question_type"] == "qcm"
    pending[0]({1: {**QUESTION}, 2: {**QUESTION, "question": "Et la seconde ?"}})
    assert len(got) == 1
    later: list = []
    intensive.unit_question(doc_id, 3, 2, later.append, generator=slow)
    assert later and later[0]["question"] == "Et la seconde ?" and len(pending) == 1
