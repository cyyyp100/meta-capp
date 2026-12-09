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
    ]}
    questions = parse_intensive_questions(raw)
    assert set(questions) == {1, 3}
    assert questions[1]["explanation"] and questions[3]["choices"] == []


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
