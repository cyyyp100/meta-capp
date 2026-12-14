"""QCM corrigés tout de suite, et « Question incorrecte » (B7).

Le QCM arrive avec son explication et la carte proposée, écrites par le modèle
avec la question. La correction se fait alors sur place, sans aucun appel au
modèle ; la carte automatique est créée comme avant. « Question incorrecte »
efface la question, ses réponses, la carte qu'elle a créée (si l'élève ne l'a
pas retouchée) et son effet sur les jauges — et rejouer ne change rien de plus.
"""

_QCM = {
    "question_type": "qcm",
    "question": "Quel organite capte la lumière ?",
    "choices": ["La mitochondrie", "Le chloroplaste", "Le noyau"],
    "expected_answer": "Le chloroplaste",
    "explanation": "Le chloroplaste porte la chlorophylle, qui capte l'énergie lumineuse.",
    "flashcard": {"front": "Quel organite capte la lumière ?", "back": "Le chloroplaste", "tags": [], "difficulty": 2},
}


def _receive(ws, wanted: str) -> dict:
    for _ in range(20):
        event = ws.receive_json()
        if event.get("type") == wanted:
            return event
    raise AssertionError(f"pas de {wanted}")


def _setup(client, monkeypatch, question=None):
    """Un document, une question préparée, et un modèle qui NE DOIT PAS servir."""
    from db.documents import upsert_document
    from llm import ollama_client
    from services import assistant

    doc_id = upsert_document("/tmp/qcm_b7.pdf", "qcm_b7.pdf", 5, "pdfium_scroll", False)
    monkeypatch.setattr(
        assistant, "generate_page_question", lambda d, p, ok, err, **kw: ok(dict(question or _QCM))
    )
    model_calls: list = []

    def no_model(context, ok, err, model=""):
        model_calls.append(context)
        ok({"verdict": "partial", "feedback": "du modèle", "completion": "", "hint": "", "metacog_signals": {}})

    monkeypatch.setattr(ollama_client, "evaluate_answer_async", no_model)
    real = assistant.evaluate_page_answer
    monkeypatch.setattr(assistant, "evaluate_page_answer", lambda *a, **kw: real(*a, evaluator=no_model, **kw))
    return doc_id, model_calls


def _answer(ws, choice: str) -> dict:
    ws.send_json({"type": "start_qa", "page": 1})
    question = _receive(ws, "qa_question")
    assert "expected_answer" not in question and "explanation" not in question  # la vérité reste au serveur
    ws.send_json({"type": "qa_answer", "question": question["question"], "answer": choice, "page": 1})
    return _receive(ws, "qa_feedback")


def test_a_qcm_is_corrected_without_the_model(client, monkeypatch):
    from db.flashcards import get_flashcards

    doc_id, model_calls = _setup(client, monkeypatch)
    with client.websocket_connect(f"/api/reader/{doc_id}/stream") as ws:
        feedback = _answer(ws, "Le chloroplaste")
    assert model_calls == []
    assert feedback["verdict"] == "correct"
    assert feedback["feedback"] == _QCM["explanation"]
    assert feedback["flashcard_created"] is True
    assert any(c["source"] == "auto" and c["back"] == "Le chloroplaste" for c in get_flashcards(document_id=doc_id))


def test_a_wrong_choice_is_told_the_right_one(client, monkeypatch):
    doc_id, model_calls = _setup(client, monkeypatch)
    with client.websocket_connect(f"/api/reader/{doc_id}/stream") as ws:
        feedback = _answer(ws, "Le noyau")
    assert model_calls == []
    assert feedback["verdict"] == "incorrect"
    assert "Le chloroplaste" in feedback["feedback"] and _QCM["explanation"] in feedback["feedback"]
    assert feedback["flashcard_created"] is False


def test_a_qcm_without_its_explanation_still_goes_to_the_model(client, monkeypatch):
    doc_id, model_calls = _setup(client, monkeypatch, {**_QCM, "explanation": ""})
    with client.websocket_connect(f"/api/reader/{doc_id}/stream") as ws:
        feedback = _answer(ws, "Le chloroplaste")
    assert len(model_calls) == 1
    assert feedback["verdict"] == "correct"  # le verdict objectif s'impose toujours


def test_flagging_erases_the_question_its_card_and_its_effect(client, monkeypatch):
    from db import get_connection
    from db.flashcards import get_flashcards
    from services import session

    doc_id, _calls = _setup(client, monkeypatch)
    seen: list = []
    real_revert = session.LiveGauges.revert

    def spy_revert(self, deltas):
        seen.append((dict(self.values()), dict(deltas)))
        result = real_revert(self, deltas)
        seen.append(dict(self.values()))
        return result

    monkeypatch.setattr(session.LiveGauges, "revert", spy_revert)
    with client.websocket_connect(f"/api/reader/{doc_id}/stream") as ws:
        feedback = _answer(ws, "Le chloroplaste")
        assert feedback["flashcard_created"] is True
        ws.send_json({"type": "flag_question"})
        flagged = _receive(ws, "question_flagged")
        assert flagged == {"type": "question_flagged", "removed": True, "flashcard_removed": True}
        ws.send_json({"type": "flag_question"})  # rejouer : plus rien à effacer
        assert _receive(ws, "question_flagged")["removed"] is False

    conn = get_connection()
    assert conn.execute("SELECT COUNT(*) FROM questions WHERE document_id=?", (doc_id,)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == 0
    assert not any(c["source"] == "auto" for c in get_flashcards(document_id=doc_id))
    (before, deltas), after = seen[0], seen[1]
    assert any(deltas.values())  # la bonne réponse avait bien fait bouger les jauges
    for criterion, delta in deltas.items():
        assert abs(after[criterion] - (before[criterion] - delta)) < 1e-9


def test_a_card_the_learner_edited_is_kept(client, monkeypatch):
    from db.flashcards import get_flashcards, update_flashcard

    doc_id, _calls = _setup(client, monkeypatch)
    with client.websocket_connect(f"/api/reader/{doc_id}/stream") as ws:
        _answer(ws, "Le chloroplaste")
        card = next(c for c in get_flashcards(document_id=doc_id) if c["source"] == "auto")
        update_flashcard(card["id"], front=card["front"], back="Le chloroplaste, siège de la photosynthèse")
        ws.send_json({"type": "flag_question"})
        assert _receive(ws, "question_flagged")["flashcard_removed"] is False
    assert any(c["id"] == card["id"] for c in get_flashcards(document_id=doc_id))


def test_a_qcm_whose_answer_is_no_choice_is_rejected():
    from llm.schema_json import parse_question

    raw = {**_QCM, "paragraph_mask": {"enabled": False}, "evaluation_criteria": ["x"]}
    assert parse_question({**raw, "expected_answer": "La vacuole"}) is None
    assert parse_question({**raw, "expected_answer": "B"})["expected_answer"] == "B"


def test_the_prepared_correction_is_bounded(monkeypatch):
    from config import settings
    from llm.schema_json import parse_question

    raw = {**_QCM, "paragraph_mask": {"enabled": False}, "evaluation_criteria": ["x"]}
    monkeypatch.setattr(settings, "QUESTION_EXPLANATION_MAX_CHARS", 30)
    monkeypatch.setattr(settings, "QUESTION_FLASHCARD_MAX_CHARS", 10)
    parsed = parse_question(raw)
    assert len(parsed["explanation"]) <= 31 and parsed["explanation"].endswith("…")
    assert parsed["flashcard"] is None  # trop longue : écartée, la question reste
    other = parse_question({**raw, "question_type": "open", "choices": []})
    assert other["explanation"] == "" and other["flashcard"] is None


def test_flagging_a_wrong_answer_leaves_no_trace_in_the_session_memory(client, monkeypatch):
    """Relecture de B6–B9 : la mémoire de séance gardait la réponse retirée —
    une « difficulté » dans la synthèse, une réponse de plus pour la fatigue."""
    from services.session_memory import SessionMemory

    memories: list = []
    real_init = SessionMemory.__init__

    def spy_init(self, *args, **kwargs):
        real_init(self, *args, **kwargs)
        memories.append(self)

    monkeypatch.setattr(SessionMemory, "__init__", spy_init)
    doc_id, _calls = _setup(client, monkeypatch)
    with client.websocket_connect(f"/api/reader/{doc_id}/stream") as ws:
        assert _answer(ws, "Le noyau")["verdict"] == "incorrect"
        memory = memories[-1]
        assert memory.answers_count() == 1 and memory.difficulties
        ws.send_json({"type": "flag_question"})
        assert _receive(ws, "question_flagged")["removed"] is True
    assert memory.answers_count() == 0
    assert not any(d["kind"] == "incorrect_answer" for d in memory.difficulties)


def test_the_memory_forgets_only_the_answer_it_is_told():
    from services.session_memory import SessionMemory

    memory = SessionMemory()
    memory.on_answer(2, "incorrect", chars=12)
    memory.on_answer(3, "correct", chars=40)
    assert memory.forget_last_answer(2, "incorrect") is False  # pas la dernière
    assert memory.forget_last_answer(3, "correct") is True
    assert memory.answers_count() == 1
    assert memory.forget_last_answer(2, "incorrect") is True
    assert memory.answers_count() == 0 and not memory.difficulties
