"""Le lecteur suit le mode de lecture (lot D).

En Lecture, Clikoda ne pose aucune question (« Quiz-moi » compris), ne prend
jamais la parole d'elle-même et ne crée aucune carte d'office ; elle répond
quand on lui demande. Le mode est relu dans le réglage quand il change, jamais
pris du message, et noté au journal de la séance.
"""


def _receive(ws, wanted: str) -> dict:
    for _ in range(20):
        event = ws.receive_json()
        if event.get("type") == wanted:
            return event
    raise AssertionError(f"pas de {wanted}")


def test_reading_mode_asks_no_question(client, monkeypatch):
    from db.documents import upsert_document
    from services import assistant, preferences

    doc_id = upsert_document("/tmp/lecture.pdf", "lecture.pdf", 5, "pdfium_scroll", False)
    preferences.update_preferences({"reading_mode": "lecture"})
    asked: list = []
    monkeypatch.setattr(assistant, "generate_page_question", lambda *a, **k: asked.append(a))
    monkeypatch.setattr(
        assistant, "answer_question", lambda d, p, q, ok, err, **kw: ok({"answer": "Réponse.", "highlights": []})
    )
    with client.websocket_connect(f"/api/reader/{doc_id}/stream") as ws:
        ws.send_json({"type": "start_qa", "page": 1})
        refused = _receive(ws, "system")
        assert "Lecture" in refused["message"] or "Reading" in refused["message"]
        ws.send_json({"type": "ask", "question": "C'est quoi ?", "page": 1})
        assert _receive(ws, "answer")["answer"] == "Réponse."  # elle répond quand on demande
    assert asked == []


def test_reading_mode_creates_no_card_and_studying_does(client, monkeypatch):
    from db.documents import upsert_document
    from db.flashcards import get_flashcards
    from services import assistant, preferences

    card = {"front": "Que capte le chloroplaste ?", "back": "La lumière.", "tags": [], "difficulty": 2}
    monkeypatch.setattr(
        assistant, "evaluate_page_answer",
        lambda d, p, q, a, ok, err, **kw: ok({"verdict": "correct", "feedback": "Oui.", "flashcard": card}),
    )
    monkeypatch.setattr(
        assistant, "generate_page_question",
        lambda d, p, ok, err, **kw: ok({"question": "Q ?", "choices": None, "question_type": "open"}),
    )
    doc_id = upsert_document("/tmp/etude.pdf", "etude.pdf", 5, "pdfium_scroll", False)
    with client.websocket_connect(f"/api/reader/{doc_id}/stream") as ws:
        ws.send_json({"type": "start_qa", "page": 1})
        question = _receive(ws, "qa_question")
        # Le mode passe en Lecture pendant la séance : relu, il s'applique tout de suite.
        preferences.update_preferences({"reading_mode": "lecture"})
        ws.send_json({"type": "reading_mode"})
        ws.send_json({"type": "qa_answer", "question": question["question"], "answer": "La lumière.", "page": 1})
        assert _receive(ws, "qa_feedback")["flashcard_created"] is False
    assert get_flashcards(document_id=doc_id) == []


def test_the_policy_stays_silent_in_reading_mode(monkeypatch):
    """Témoin compris : la même politique, cadence relâchée, parle quand le
    mode le permet, et se tait en Lecture."""
    from services import intervention
    from services.intervention import AssistantInterventionPolicy
    from services.session_memory import SessionMemory

    modes = ("discret", "normal", "coach")
    for name in ("ASSISTANT_DWELL_TRIGGER_S", "ASSISTANT_GLOBAL_COOLDOWN", "ASSISTANT_PAGE_COOLDOWN", "ASSISTANT_WARMUP_S"):
        monkeypatch.setattr(intervention, name, dict.fromkeys(modes, 0.0))

    def run(spontaneous: bool) -> list:
        asked: list = []
        policy = AssistantInterventionPolicy(
            memory=SessionMemory(),
            get_mode=lambda: "coach",
            get_gauges=lambda: {"attention": 10.0},
            get_current_page=lambda: 1,
            get_page_text=lambda page: "Un long texte de page. " * 40,
            request_decision=lambda ctx, cb: asked.append(ctx),
            on_intervention=lambda result: None,
            get_spontaneous=lambda: spontaneous,
        )
        policy.start_reading()
        for _ in range(3):
            policy.tick()
        return asked

    assert run(True)  # témoin : l'attention basse la fait parler
    assert run(False) == []


def test_switching_to_study_restores_the_remembered_submode(client, monkeypatch):
    """Relecture de D : en passant de Lecture à Étude, le lecteur gardait son
    sous-mode « normal » au lieu du « discret » mémorisé — l'interface disait
    que Clikoda se tairait, et elle intervenait."""
    from db.documents import upsert_document
    from server.routers import reading
    from services import preferences

    seen: list = []
    real_policy = reading.AssistantInterventionPolicy

    def spy_policy(*args, **kwargs):
        seen.append(kwargs["get_mode"])
        return real_policy(*args, **kwargs)

    monkeypatch.setattr(reading, "AssistantInterventionPolicy", spy_policy)
    preferences.update_preferences({"reading_mode": "lecture", "assistant_submode": "discret"})
    doc_id = upsert_document("/tmp/sous-mode.pdf", "sous-mode.pdf", 5, "pdfium_scroll", False)
    with client.websocket_connect(f"/api/reader/{doc_id}/stream") as ws:
        ws.send_json({"type": "start_qa", "page": 1})
        _receive(ws, "system")  # refusé en Lecture : le lecteur est ouvert, en Lecture
        assert seen and seen[-1]() == "normal"
        preferences.update_preferences({"reading_mode": "etude"})
        ws.send_json({"type": "reading_mode"})
        ws.send_json({"type": "start_qa", "page": 1})
        _receive(ws, "loading")
    assert seen[-1]() == "discret"
