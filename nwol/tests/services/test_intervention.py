# Politique d'intervention — moteur unique partagé par le lecteur web.
#
# Ces tests couvrent les garde-fous que le chemin web n'avait pas avant
# l'unification (plafond d'interventions, cooldown par page, déclencheur
# `hard_page`) et vérifient qu'aucun seuil n'est réintroduit en dur.
import time

import pytest

from services.intervention import (
    AssistantInterventionPolicy,
    _is_math_heavy,
    detect_answer_fatigue,
)
from services.session_memory import SessionMemory


def make_policy(monkeypatch, **overrides):
    """Politique branchée sur des décisions LLM immédiates et acceptées."""
    from services import intervention

    modes = ("discret", "normal", "coach")
    defaults = {"dwell": 0.0, "cooldown": 0.0, "page_cooldown": 0.0, "warmup": 0.0}
    defaults.update(overrides)
    monkeypatch.setattr(intervention, "ASSISTANT_DWELL_TRIGGER_S", dict.fromkeys(modes, defaults["dwell"]))
    monkeypatch.setattr(intervention, "ASSISTANT_GLOBAL_COOLDOWN", dict.fromkeys(modes, defaults["cooldown"]))
    monkeypatch.setattr(intervention, "ASSISTANT_PAGE_COOLDOWN", dict.fromkeys(modes, defaults["page_cooldown"]))
    monkeypatch.setattr(intervention, "ASSISTANT_WARMUP_S", dict.fromkeys(modes, defaults["warmup"]))

    memory = SessionMemory()
    memory.on_page_view(1)
    fired: list[dict] = []
    contexts: list[dict] = []
    page = {"n": 1}

    policy = AssistantInterventionPolicy(
        memory=memory,
        get_mode=lambda: "normal",
        get_gauges=lambda: {"attention": 100.0},
        get_current_page=lambda: page["n"],
        get_page_text=lambda p: "texte de page ordinaire. " * 40,
        request_decision=lambda ctx, done: (contexts.append(ctx), done({"should_intervene": True, "kind": "offer_help"}))[1],
        on_intervention=fired.append,
    )
    policy.start_reading()
    return policy, memory, fired, contexts, page


def test_max_interventions_per_window_is_enforced(monkeypatch):
    # Garde-fou absent du chemin web avant l'unification.
    from services import intervention

    monkeypatch.setattr(intervention, "ASSISTANT_MAX_INTERVENTIONS", 3)
    policy, memory, fired, _ctx, page = make_policy(monkeypatch)

    for n in range(2, 12):  # une page neuve à chaque tour -> un déclencheur à chaque tour
        policy.tick()
        page["n"] = n
        memory.on_page_view(n)

    assert len(fired) == 3


def test_the_local_edition_has_no_cap(monkeypatch):
    """Retour d'usage (2026-10-21) : « au bout d'un certain nombre d'interventions,
    elles s'arrêtent ». L'édition locale ne plafonne plus : seuls les cooldowns,
    le warm-up et l'anti-répétition règlent la cadence."""
    from config import settings

    assert settings.ASSISTANT_MAX_INTERVENTIONS is None
    policy, memory, fired, _ctx, page = make_policy(monkeypatch)

    for n in range(2, 32):  # trente pages, un déclencheur à chacune
        policy.tick()
        page["n"] = n
        memory.on_page_view(n)

    assert len(fired) == 30


def test_a_long_session_is_never_silenced_for_good(monkeypatch):
    """Régression (journal du 2026-10-20) : le plafond était par SÉANCE. Sur une
    lecture de 3 h, les six interventions sont tombées dans la première heure,
    puis Clikoda s'est tue jusqu'à la fin — 2 h 47 sans une question. Le plafond
    porte maintenant sur une fenêtre glissante : la plus ancienne en sort, une
    place se libère."""
    from services import intervention

    clock = {"t": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(intervention, "ASSISTANT_MAX_INTERVENTIONS", 3)
    monkeypatch.setattr(intervention, "ASSISTANT_INTERVENTION_WINDOW_S", 3600.0)
    policy, memory, fired, _ctx, page = make_policy(monkeypatch)

    def tick_then_turn_page(step_s: float) -> None:
        policy.tick()
        page["n"] += 1
        memory.on_page_view(page["n"])
        clock["t"] += step_s

    for _ in range(3):  # trois interventions, une toutes les dix minutes
        tick_then_turn_page(600.0)
    assert len(fired) == 3
    while clock["t"] < 1000.0 + 3600.0:  # plafond atteint pour le reste de l'heure
        tick_then_turn_page(300.0)
    assert len(fired) == 3

    clock["t"] = 1000.0 + 3600.0 + 1.0  # la première sort de la fenêtre
    policy.tick()
    assert len(fired) == 4


def test_a_pause_does_not_age_the_window(monkeypatch):
    """La fenêtre se compte en temps de LECTURE, comme les cooldowns : une
    longue pause ne fait pas sortir une intervention de la fenêtre."""
    from services import intervention

    clock = {"t": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(intervention, "ASSISTANT_MAX_INTERVENTIONS", 1)
    monkeypatch.setattr(intervention, "ASSISTANT_INTERVENTION_WINDOW_S", 3600.0)
    policy, memory, fired, _ctx, page = make_policy(monkeypatch)

    policy.tick()
    assert len(fired) == 1
    page["n"] = 2
    memory.on_page_view(2)
    clock["t"] += 1800.0 + 3000.0  # 30 min de lecture, 50 min de pause
    policy.skip(3000.0)
    policy.tick()
    assert len(fired) == 1  # 30 min de lecture seulement depuis l'intervention

    clock["t"] += 1801.0
    policy.tick()
    assert len(fired) == 2


def test_page_cooldown_blocks_second_intervention_on_same_page(monkeypatch):
    # Cooldown PAR PAGE : absent du chemin web avant l'unification.
    policy, _memory, fired, _ctx, _page = make_policy(monkeypatch, page_cooldown=3600.0)

    policy.tick()
    assert len(fired) == 1
    # Même page, cooldown d'une heure : plus rien, même si le cooldown global est nul.
    policy._fired_reasons.clear()  # neutralise l'anti-répétition par raison
    policy.tick()
    assert len(fired) == 1


def test_first_intervention_fires_on_a_freshly_booted_machine(monkeypatch):
    # Régression CI : `time.monotonic()` a une origine ARBITRAIRE (uptime de la
    # machine). Sur un runner fraîchement démarré il vaut quelques centaines de
    # secondes seulement ; une sentinelle « jamais encore intervenu » à 0.0
    # rendait donc TOUS les cooldowns actifs et la toute première intervention
    # de la session ne partait jamais. Sur un poste allumé depuis des heures le
    # même code passait — d'où un test vert en local et rouge en CI.
    monkeypatch.setattr(time, "monotonic", lambda: 12.0)
    policy, _memory, fired, _ctx, _page = make_policy(monkeypatch, page_cooldown=3600.0, cooldown=240.0)

    policy.tick()

    assert len(fired) == 1


def test_silent_until_reading_starts(monkeypatch):
    # Le sas d'entrée (mise en condition + cartes de révision) n'est pas de la
    # lecture : tant que le lecteur ne l'a pas franchi, aucune intervention, même
    # warm-up à zéro.
    policy, _memory, fired, _ctx, _page = make_policy(monkeypatch)
    policy._opened_at = None  # socket ouvert, sas pas encore franchi

    for _ in range(5):
        policy.tick()
    assert fired == []

    policy.start_reading()
    policy.tick()
    assert len(fired) == 1


def test_warmup_counts_from_reading_start_not_from_opening(monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["t"])
    policy, _memory, fired, _ctx, _page = make_policy(monkeypatch, warmup=240.0)
    policy._opened_at = None  # ouverture du document à t=1000

    clock["t"] = 1300.0  # cinq minutes dans le sas : plus que le warm-up entier
    policy.start_reading()
    policy.tick()
    assert fired == []  # le warm-up part de l'entrée dans la lecture

    clock["t"] = 1300.0 + 240.0
    policy.tick()
    assert len(fired) == 1

    # Un second signal d'entrée ne relance pas le silence en pleine lecture.
    policy.start_reading()
    assert policy._opened_at == 1300.0


def test_hard_page_trigger_on_math_density(monkeypatch):
    # Déclencheur `hard_page` (densité mathématique) : absent du chemin web.
    # dwell=inf neutralise `long_dwell` pour isoler le signal testé ; les
    # déclencheurs « doux » demandent un temps de lecture minimal, qu'on simule.
    policy, memory, _fired, contexts, _page = make_policy(monkeypatch, dwell=float("inf"))
    memory._entered_at = time.monotonic() - 60.0
    formula = "f(x) = ∑ λ_i × ∫ √(x^2 ± σ) ∂x ≈ μ ≤ Ω / θ " * 12
    policy._get_page_text = lambda p: formula

    policy.tick()

    assert contexts and contexts[0]["trigger"] == "hard_page"


def test_discret_mode_never_intervenes(monkeypatch):
    policy, _memory, fired, _ctx, _page = make_policy(monkeypatch)
    policy._get_mode = lambda: "discret"

    for _ in range(5):
        policy.tick()

    assert fired == []


def test_busy_suspends_interventions(monkeypatch):
    # Question bloquante en cours -> silence (set_busy depuis le WebSocket).
    policy, _memory, fired, _ctx, _page = make_policy(monkeypatch)

    policy.set_busy(True)
    policy.tick()
    assert fired == []

    policy.set_busy(False)
    policy.tick()
    assert len(fired) == 1


def test_thresholds_come_from_settings_not_literals():
    """Anti-régression : la cadence doit rester pilotée par config/settings.py."""
    import inspect

    from services import intervention

    source = inspect.getsource(intervention.AssistantInterventionPolicy)
    for name in (
        "ASSISTANT_DWELL_TRIGGER_S", "ASSISTANT_GLOBAL_COOLDOWN", "ASSISTANT_PAGE_COOLDOWN",
        "ASSISTANT_WARMUP_S", "ASSISTANT_MAX_INTERVENTIONS", "ASSISTANT_INTERVENTION_WINDOW_S",
    ):
        assert name in source, f"{name} n'est plus lu par la politique"


@pytest.mark.parametrize(
    "text,expected",
    [
        ("", False),
        ("Un paragraphe de prose tout à fait ordinaire. " * 10, False),
        ("∑ λ ∫ √ ± × ÷ ≈ ≤ ≥ ∂ ∇ = f(x) " * 30, True),
    ],
)
def test_is_math_heavy(text, expected):
    assert _is_math_heavy(text) is expected


# ── Fatigue : les réponses rétrécissent ─────────────────────────────────────
# Le signal « il n'apprend plus ». La longueur des réponses était calculée à
# chaque évaluation puis jetée : rien n'en gardait la SÉRIE, donc rien ne
# pouvait voir une production qui s'effondre.


@pytest.mark.parametrize(
    "lengths,expected",
    [
        ([], False),
        ([200, 100], False),        # fenêtre incomplète
        ([200, 120, 40], True),
        ([200, 40, 120], False),    # ça remonte : ce n'est pas une chute
        ([200, 120, 119], False),   # décroît à peine
        ([30, 20, 10], False),      # a toujours écrit court : rien à conclure
    ],
)
def test_detect_answer_fatigue(lengths, expected):
    assert detect_answer_fatigue(lengths) is expected


def test_answer_fatigue_fires_then_waits_a_whole_new_window(monkeypatch):
    # dwell=inf neutralise `long_dwell` : on isole le signal testé.
    policy, memory, _fired, contexts, _page = make_policy(monkeypatch, dwell=float("inf"))

    memory.on_answer(1, "correct", chars=180)
    memory.on_answer(1, "partial", chars=90)
    policy.tick()
    assert contexts == []  # deux réponses seulement : la fenêtre n'est pas pleine

    memory.on_answer(1, "partial", chars=40)
    policy.tick()
    assert contexts[-1]["trigger"] == "answer_fatigue"
    # Le prompt reçoit ce qui a été observé, pas un vague « tu sembles fatigué ».
    assert contexts[-1]["answer_lengths"] == [180, 90, 40]

    # Une réponse de plus ne relance pas le signal : il faut une fenêtre ENTIÈRE
    # de nouvelles réponses. Sans ce réarmement, la fatigue repartirait à chaque
    # tick — l'anti-répétition par (page, raison) ne la couvre pas, puisqu'elle
    # parle de la session et non de la page.
    memory.on_answer(1, "partial", chars=25)
    policy.tick()
    assert len(contexts) == 1


def test_fatigue_outranks_the_page_signals(monkeypatch):
    # Quand la production s'effondre, la bonne réaction est une pause — pas une
    # question de plus sur la page où l'étudiant traîne depuis dix minutes.
    policy, memory, _fired, contexts, _page = make_policy(monkeypatch)
    memory._entered_at = time.monotonic() - 600.0
    for chars in (200, 110, 45):
        memory.on_answer(1, "partial", chars=chars)

    policy.tick()

    assert contexts[-1]["trigger"] == "answer_fatigue"


# ── Formules à venir ────────────────────────────────────────────────────────
# `hard_page` ne regardait que la page affichée, et arrivait derrière le
# plancher de dwell : il ne pouvait que constater un blocage déjà installé.


def _formula_page() -> str:
    return "f(x) = ∑ λ_i × ∫ √(x^2 ± σ) ∂x ≈ μ ≤ Ω / θ " * 12


def test_math_ahead_warns_before_reaching_the_formulas(monkeypatch):
    policy, memory, _fired, contexts, _page = make_policy(monkeypatch, dwell=float("inf"))
    memory._entered_at = time.monotonic() - 60.0
    prose = "un paragraphe de prose parfaitement ordinaire. " * 40
    policy._get_page_text = lambda p: _formula_page() if p == 2 else prose

    policy.tick()

    assert contexts[-1]["trigger"] == "math_ahead"
    # La page suivante voyage à part : `page_text` reste la page AFFICHÉE, seule
    # dans laquelle les surlignages savent retrouver une citation.
    assert contexts[-1]["page_text"].startswith("un paragraphe de prose")
    assert "∑" in contexts[-1]["next_page_text"]


def test_math_ahead_stays_silent_once_the_formulas_are_on_screen(monkeypatch):
    # Annoncer des formules à quelqu'un qui en lit déjà n'apprend rien : ce
    # cas-là, c'est `hard_page`.
    policy, memory, _fired, contexts, _page = make_policy(monkeypatch, dwell=float("inf"))
    memory._entered_at = time.monotonic() - 60.0
    policy._get_page_text = lambda p: _formula_page()

    policy.tick()

    assert contexts[-1]["trigger"] == "hard_page"


def test_stagnant_since_resets_on_interaction() -> None:
    """Un geste (scroll, souris, clavier) remet l'immobilité à zéro sans changer
    la page : lire une deuxième colonne n'est pas du décrochage."""
    memory = SessionMemory()
    memory.on_page_view(3, now=1000.0)
    assert memory.stagnant_since(1200.0) == 200.0
    assert memory.current_dwell(1200.0) == 200.0
    memory.on_interaction(now=1190.0)
    assert memory.stagnant_since(1200.0) == 10.0
    # Le dwell, lui, ne bouge pas : `long_dwell` continue de lire le temps sur la page.
    assert memory.current_dwell(1200.0) == 200.0
    # Jamais plus que le dwell (interaction antérieure à l'entrée sur la page).
    memory.on_page_view(4, now=1300.0)
    assert memory.stagnant_since(1305.0) == 5.0


def test_a_pause_is_skipped_by_dwell_and_stagnation() -> None:
    """Une pause n'est ni du temps sur la page, ni de l'immobilité : à la
    reprise, le dwell repart exactement d'où il s'était arrêté."""
    memory = SessionMemory()
    memory.on_page_view(2, now=1000.0)
    memory.on_interaction(now=1050.0)
    # Pause de 1000 s entre t=1100 et t=2100.
    memory.skip(1000.0)
    assert memory.current_dwell(2100.0) == 100.0
    assert memory.stagnant_since(2100.0) == 50.0
    memory.flush(2130.0)
    assert memory.dwell_by_page[2] == 130.0


def test_a_pause_freezes_warmup_and_cooldowns(monkeypatch):
    """Une pause de dix minutes ne doit pas « consommer » le cooldown : sans ça,
    Clikoda intervenait à la seconde où l'élève revenait."""
    clock = {"t": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["t"])
    policy, _memory, fired, _ctx, _page = make_policy(monkeypatch, cooldown=240.0, warmup=120.0)
    policy._opened_at = None
    policy.start_reading()  # warm-up de 120 s à partir de t=1000

    clock["t"] = 1060.0  # 60 s de lecture, puis 600 s de pause
    clock["t"] += 600.0
    policy.skip(600.0)
    policy.tick()
    assert fired == []  # il reste 60 s de warm-up : la pause n'en a rien mangé

    clock["t"] += 60.0
    policy.tick()
    assert len(fired) == 1

    # Même chose pour le cooldown global : 100 s de lecture, 900 s de pause.
    policy._fired_reasons.clear()
    clock["t"] += 100.0 + 900.0
    policy.skip(900.0)
    policy.tick()
    assert len(fired) == 1
    clock["t"] += 140.0
    policy.tick()
    assert len(fired) == 2


def test_a_decision_returning_during_a_pause_never_happened(monkeypatch):
    """Décision partie avant la pause, revenue pendant : l'élève ne l'a pas vue.
    Elle ne doit compter ni dans le plafond, ni dans le cooldown, ni dans
    l'anti-répétition — à la reprise, le même signal peut être redonné."""
    policy, _memory, fired, _ctx, _page = make_policy(monkeypatch, cooldown=3600.0)
    in_flight: list = []
    policy._request_decision = lambda ctx, done: in_flight.append(done)

    policy.tick()
    assert len(in_flight) == 1  # décision demandée, LLM en train de répondre
    policy.set_paused(True)
    in_flight.pop()({"should_intervene": True, "kind": "offer_help"})
    assert fired == []
    assert policy._recent == []

    policy.tick()  # toujours en pause : aucune nouvelle demande
    assert in_flight == []

    policy.set_paused(False)
    policy.tick()  # ni cooldown d'une heure, ni raison déjà « tirée »
    assert len(in_flight) == 1
    in_flight.pop()({"should_intervene": True, "kind": "offer_help"})
    assert len(fired) == 1


def test_a_decision_returning_while_clikoda_is_busy_never_happened(monkeypatch):
    """Décision partie quand Clikoda était libre, revenue pendant qu'elle
    travaille (l'élève a lancé « Quiz-moi », une question attend sa réponse) :
    livrée, elle tomberait par-dessus. Jetée comme pendant une pause — ni
    plafond, ni cooldown, ni anti-répétition consommés."""
    policy, _memory, fired, _ctx, _page = make_policy(monkeypatch, cooldown=3600.0)
    in_flight: list = []
    policy._request_decision = lambda ctx, done: in_flight.append(done)

    policy.tick()
    assert len(in_flight) == 1
    policy.set_busy(True)
    in_flight.pop()({"should_intervene": True, "kind": "ask_question"})
    assert fired == []
    assert policy._recent == []

    policy.tick()  # toujours occupée : aucune nouvelle demande
    assert in_flight == []

    policy.set_busy(False)
    policy.tick()
    assert len(in_flight) == 1
    in_flight.pop()({"should_intervene": True, "kind": "offer_help"})
    assert len(fired) == 1


def test_a_dropped_fatigue_signal_is_rearmed(monkeypatch):
    """Le signal de fatigue se consomme à la détection : jeté pendant une pause,
    il doit revenir à la reprise, pas attendre une fenêtre entière de réponses."""
    from services import intervention

    policy, memory, fired, contexts, _page = make_policy(monkeypatch)
    monkeypatch.setattr(intervention, "detect_answer_fatigue", lambda lengths: True)
    for chars in (400, 300, 200, 100, 50, 20):
        memory.on_answer(1, "partial", chars=chars)
    in_flight: list = []
    policy._request_decision = lambda ctx, done: (contexts.append(ctx), in_flight.append(done))

    policy.tick()
    assert contexts[-1]["trigger"] == "answer_fatigue"
    policy.set_paused(True)
    in_flight.pop()({"should_intervene": True, "kind": "suggest_pause"})
    policy.set_paused(False)

    policy.tick()
    assert contexts[-1]["trigger"] == "answer_fatigue"


def test_a_decision_returning_after_silence_was_asked_never_happened(monkeypatch):
    """Relecture de D : une décision partie en Étude, revenue après le passage
    en Lecture (ou en discret), livrait encore une intervention — parfois une
    question bloquante — alors que l'élève avait demandé le silence."""
    spontaneous = [True]
    policy, _memory, fired, _ctx, _page = make_policy(monkeypatch, cooldown=3600.0)
    policy._get_spontaneous = lambda: spontaneous[0]
    in_flight: list = []
    policy._request_decision = lambda ctx, done: in_flight.append(done)

    policy.tick()
    assert len(in_flight) == 1
    spontaneous[0] = False  # passage en Lecture pendant la décision
    in_flight.pop()({"should_intervene": True, "kind": "ask_question"})
    assert fired == [] and policy._recent == []

    spontaneous[0] = True
    policy.tick()  # ni cooldown, ni raison consommés
    assert len(in_flight) == 1
