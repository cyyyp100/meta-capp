# services/intervention.py — Politique d'intervention autonome de l'assistant.
#
# Surveille la lecture (temps sur page, retours, jauges, densité mathématique
# de la page courante ET de la suivante, questions répétées, rétrécissement des
# réponses) et demande au LLM une décision structurée
# {should_intervene, kind, message, question}. Les cooldowns global et par page
# évitent un assistant trop bavard ; le mode « discret » coupe tout.
#
# UI-agnostique : tout entre et sort par callbacks, et TOUS les seuils viennent
# de `config/settings.py` — c'est la source de vérité unique de la cadence de
# Clikoda. Ne jamais réintroduire de valeur en dur ici ou chez un appelant.
from __future__ import annotations

import logging
import re
import time
from typing import Callable

from config.settings import (
    ASSISTANT_DWELL_TRIGGER_S,
    ASSISTANT_FATIGUE_MIN_CHARS,
    ASSISTANT_FATIGUE_SHRINK_RATIO,
    ASSISTANT_FATIGUE_WINDOW,
    ASSISTANT_GLOBAL_COOLDOWN,
    ASSISTANT_INTERVENTION_WINDOW_S,
    ASSISTANT_LOW_ATTENTION,
    ASSISTANT_MATH_AHEAD_DWELL_S,
    ASSISTANT_MAX_INTERVENTIONS,
    ASSISTANT_PAGE_COOLDOWN,
    ASSISTANT_QUESTIONS_TRIGGER,
    ASSISTANT_REVISIT_TRIGGER,
    ASSISTANT_WARMUP_S,
)
from services import llm_models
from services.session_memory import SessionMemory

logger = logging.getLogger("services.intervention")

INTERVENTION_KINDS = {"offer_help", "ask_question", "suggest_pause", "rephrase_offer", "review_flashcard"}

# Déclencheurs qui parlent de la SESSION, pas de la page. L'anti-répétition par
# (page, raison) ne les concerne pas : sans cette exception, la fatigue se
# rejouerait à chaque changement de page — et se tairait sur celle où elle a été
# détectée, alors même que l'étudiant y reste. Ils portent leur propre réarmement.
_SESSION_SCOPED_TRIGGERS = {"answer_fatigue"}

# Densité de symboles mathématiques au-delà de laquelle une page est jugée « dure ».
_MATH_CHARS_RE = re.compile(r"[=∑∫√±×÷≈≤≥∂∇λμσΩπθ^_{}\\]|\b[a-z]\([a-z]\)")
_MATH_DENSITY_THRESHOLD = 0.02
_MIN_DWELL_FOR_SOFT_TRIGGERS = 30.0
_DECLINED_COOLDOWN = 90.0
# Sentinelle « aucune intervention encore » : l'origine de time.monotonic()
# est arbitraire (uptime de la machine), donc 0.0 ne veut PAS dire « il y a
# très longtemps » — sur une machine fraîchement démarrée il vaut « à
# l'instant » et tous les cooldowns bloquent la première intervention.
_NEVER = float("-inf")


class AssistantInterventionPolicy:
    def __init__(
        self,
        memory: SessionMemory,
        get_mode: Callable[[], str],
        get_gauges: Callable[[], dict],
        get_current_page: Callable[[], int],
        get_page_text: Callable[[int], str],
        request_decision: Callable[[dict, Callable[[dict | None], None]], None],
        on_intervention: Callable[[dict], None],
        get_due_flashcard: Callable[[], dict | None] | None = None,
        get_spontaneous: Callable[[], bool] | None = None,
    ):
        self._memory = memory
        self._get_mode = get_mode
        self._get_gauges = get_gauges
        self._get_current_page = get_current_page
        self._get_page_text = get_page_text
        self._request_decision = request_decision
        self._on_intervention = on_intervention
        self._get_due_flashcard = get_due_flashcard
        # Le mode de lecture permet-il que Clikoda parle d'elle-même ? (lot D :
        # pas en Lecture). Absent : oui, comme avant les modes.
        self._get_spontaneous = get_spontaneous

        self._busy = False
        self._paused = False
        self._pending = False
        # Numéro de la décision attendue : une décision ne compte qu'une fois,
        # et celle d'avant un `reset()` ne compte plus (cf. `_handle_decision`).
        self._decision_seq = 0
        self._last_global = _NEVER
        self._last_by_page: dict[int, float] = {}
        self._fired_reasons: set[tuple[int, str]] = set()
        # Instants des interventions retenues, en temps de LECTURE (cf. `skip`) :
        # le plafond porte sur une fenêtre glissante, jamais sur la séance entière.
        self._recent: list[float] = []
        self._due_card: dict | None = None
        self._flashcard_prompted = False
        # Départ du warm-up : posé par `start_reading()`, quand le lecteur franchit
        # le sas d'entrée (mise en condition + cartes de révision). Le socket, lui,
        # s'ouvre dès l'arrivée sur le document ; compter depuis là faisait fondre
        # le warm-up pendant le sas, et la première question tombait à peine la
        # lecture commencée. Tant qu'il est nul, la politique se tait.
        self._opened_at: float | None = None
        self._warmed_up = False
        # Nombre de réponses au dernier signal de fatigue : il faut une fenêtre
        # ENTIÈRE de nouvelles réponses avant de pouvoir le redonner.
        self._fatigue_at_answers = 0
        self._next_page_text = ""

    # ------------------------------------------------------------------
    # Notifications externes
    # ------------------------------------------------------------------
    def set_busy(self, busy: bool) -> None:
        """L'assistant est occupé (réponse en cours, question Q&R active…)."""
        self._busy = busy

    def set_paused(self, paused: bool) -> None:
        """La lecture est en pause : aucune décision, et celle déjà en vol est
        abandonnée à son retour SANS compter — ni dans le plafond de la séance,
        ni dans les cooldowns, ni dans l'anti-répétition. L'élève ne l'a pas vue :
        pour la séance, elle n'a pas eu lieu."""
        self._paused = paused

    def start_reading(self) -> None:
        """Le lecteur entre dans le document : le warm-up part d'ici.

        Idempotent — seul le premier appel compte, un second ne relance pas le
        silence d'entrée au milieu de la lecture."""
        if self._opened_at is None:
            self._opened_at = time.monotonic()

    def skip(self, seconds: float) -> None:
        """Retire une pause des horloges : warm-up et cooldowns reprennent où ils
        en étaient. Sans ça, une pause de dix minutes consommait le cooldown, et
        Clikoda intervenait à la seconde où l'élève revenait."""
        seconds = max(0.0, float(seconds))
        if self._opened_at is not None:
            self._opened_at += seconds
        self._last_global += seconds  # -inf (aucune intervention) le reste
        for page in self._last_by_page:
            self._last_by_page[page] += seconds
        self._recent = [at + seconds for at in self._recent]

    def reset(self) -> None:
        self._busy = False
        self._paused = False
        self._pending = False
        self._decision_seq += 1
        self._last_global = _NEVER
        self._last_by_page.clear()
        self._fired_reasons.clear()
        self._recent.clear()
        self._due_card = None
        self._flashcard_prompted = False
        self._opened_at = None
        self._warmed_up = False
        self._fatigue_at_answers = 0
        self._next_page_text = ""

    # ------------------------------------------------------------------
    # Boucle de décision
    # ------------------------------------------------------------------
    def _silenced(self) -> bool:
        """Clikoda ne prend pas la parole d'elle-même : sous-mode discret, ou
        mode de lecture sans intervention spontanée (Lecture, lot D)."""
        if self._get_mode() == "discret":
            return True
        return self._get_spontaneous is not None and not self._get_spontaneous()

    def tick(self) -> None:
        if self._silenced() or self._busy or self._paused or self._pending:
            return
        mode = self._get_mode()
        if llm_models.economy():
            # Mode économe : Clikoda ne parle que quand on lui parle. Une
            # décision d'intervenir coûte un appel complet (~2 000 tokens lus)
            # qui, sur la machine visée, occupe l'unique worker plusieurs
            # minutes — la question que l'étudiant poserait entre-temps
            # attendrait derrière. Le mode du lecteur, lui, ne change pas : il
            # reprend ses droits dès que le mode économe s'arrête.
            return

        now = time.monotonic()
        if self._window_full(now):
            return
        # Warm-up de début de lecture : silence le temps que le lecteur entre dans le
        # document — et, avant lui, tant qu'il est encore dans le sas d'entrée. Une
        # fois écoulé, le verrou est posé pour la session et seuls les cooldowns par
        # mode gouvernent.
        if not self._warmed_up:
            if self._opened_at is None:
                return
            if now - self._opened_at < ASSISTANT_WARMUP_S.get(mode, 180.0):
                return
            self._warmed_up = True
        if now - self._last_global < ASSISTANT_GLOBAL_COOLDOWN.get(mode, 240.0):
            return

        page = self._get_current_page()
        if page < 1:
            return
        if now - self._last_by_page.get(page, _NEVER) < ASSISTANT_PAGE_COOLDOWN.get(mode, 600.0):
            return

        # Signaux à usage unique que la détection consomme : rendus si la
        # décision est jetée (pause), comme si elle n'avait jamais été demandée.
        rearm = (self._flashcard_prompted, self._due_card, self._fatigue_at_answers)
        # Tout ce qui lit la page (texte, base) AVANT de s'engager : une lecture
        # qui lève ne doit jamais laisser une décision « attendue » qui n'a pas
        # été demandée — la politique se tairait jusqu'à la fin de la séance.
        try:
            reason = self._detect_trigger(page, mode, now)
            if reason is None:
                return
            if reason not in _SESSION_SCOPED_TRIGGERS and (page, reason) in self._fired_reasons:
                return
            context = self._decision_context(page, reason, mode, now)
        except Exception:
            logger.warning("Intervention : lecture de la page %s impossible", page, exc_info=True)
            self._flashcard_prompted, self._due_card, self._fatigue_at_answers = rearm
            return

        self._fired_reasons.add((page, reason))
        self._pending = True
        self._decision_seq += 1
        seq = self._decision_seq
        logger.info("Intervention candidate page=%s raison=%s mode=%s", page, reason, mode)

        def _on_done(decision: dict | None) -> None:
            self._handle_decision(decision, page, reason, rearm, seq)

        try:
            self._request_decision(context, _on_done)
        except Exception as exc:
            logger.warning("Décision d'intervention impossible : %s", exc)
            self._pending = False

    def _decision_context(self, page: int, reason: str, mode: str, now: float) -> dict:
        context = {
            "trigger": reason,
            "page": page,
            "page_text": (self._get_page_text(page) or "")[:2500],
            "gauges": self._get_gauges(),
            "dwell_s": round(self._memory.current_dwell(now), 1),
            "visits": self._memory.visits(page),
            "user_questions_on_page": self._memory.questions_on(page),
            "mode": mode,
        }
        if reason == "flashcard_due" and self._due_card:
            context["due_flashcard_front"] = str(self._due_card.get("front") or "")
        if reason == "math_ahead":
            # Le texte de la page SUIVANTE : c'est de lui que parle l'intervention,
            # et il ne doit surtout pas remplacer `page_text` — les surlignages
            # sont cherchés dans la page affichée.
            context["next_page_text"] = self._next_page_text[:1200]
        if reason == "answer_fatigue":
            context["answer_lengths"] = self._memory.recent_answer_lengths(ASSISTANT_FATIGUE_WINDOW)
        return context

    def _handle_decision(
        self,
        decision: dict | None,
        trigger_page: int,
        reason: str,
        rearm: tuple[bool, dict | None, int],
        seq: int | None = None,
    ) -> None:
        if seq is not None and (seq != self._decision_seq or not self._pending):
            # Décision déjà comptée (rappel en double), ou d'avant un `reset()` :
            # elle ne doit ni relancer un cooldown, ni livrer une intervention.
            logger.debug("Décision d'intervention ignorée (n° %s, attendue n° %s)", seq, self._decision_seq)
            return
        self._pending = False
        if self._paused or self._busy or self._silenced():
            # Décision partie avant la pause, revenue pendant : jetée, et le
            # signal pourra être redonné à la reprise s'il tient toujours.
            # De même si Clikoda est occupée à son retour (l'élève a posé une
            # question, lancé « Quiz-moi », ou une question attend sa réponse) :
            # livrée, elle tomberait par-dessus. Et si l'élève est passé en
            # discret ou en Lecture pendant la décision : il a demandé le
            # silence. Pour la séance, elle n'a pas eu lieu — ni cooldown, ni
            # plafond consommés.
            self._fired_reasons.discard((trigger_page, reason))
            self._flashcard_prompted, self._due_card, self._fatigue_at_answers = rearm
            return
        now = time.monotonic()
        if not decision or not decision.get("should_intervene"):
            # Le LLM a jugé l'intervention inutile : petit cooldown quand même.
            self._last_global = max(self._last_global, now - ASSISTANT_GLOBAL_COOLDOWN.get(self._get_mode(), 240.0) + _DECLINED_COOLDOWN)
            return

        kind = str(decision.get("kind") or "offer_help")
        if kind not in INTERVENTION_KINDS:
            kind = "offer_help"
        if kind == "review_flashcard" and not self._due_card:
            kind = "offer_help"

        self._last_global = now
        self._last_by_page[trigger_page] = now
        self._recent.append(now)
        self._on_intervention({
            "kind": kind,
            "message": str(decision.get("message") or "").strip(),
            "question": str(decision.get("question") or "").strip(),
            "page": trigger_page,
            "highlights": list(decision.get("highlights") or []),
            "flashcard": self._due_card if kind == "review_flashcard" else None,
        })

    def _window_full(self, now: float) -> bool:
        """Le plafond est-il atteint sur la fenêtre glissante ? Les interventions
        sorties de la fenêtre sont oubliées au passage. Sans plafond
        (`ASSISTANT_MAX_INTERVENTIONS` à None, l'édition locale), jamais."""
        horizon = now - ASSISTANT_INTERVENTION_WINDOW_S
        self._recent = [at for at in self._recent if at > horizon]
        if ASSISTANT_MAX_INTERVENTIONS is None:
            return False
        return len(self._recent) >= ASSISTANT_MAX_INTERVENTIONS

    # ------------------------------------------------------------------
    # Déclencheurs
    # ------------------------------------------------------------------
    def _detect_trigger(self, page: int, mode: str, now: float) -> str | None:
        dwell = self._memory.current_dwell(now)
        self._next_page_text = ""

        # La fatigue passe avant tout le reste : quand la production rétrécit,
        # la bonne réaction est une pause, pas une question de plus.
        if self._fatigue_detected():
            return "answer_fatigue"

        if self._memory.questions_on(page) >= ASSISTANT_QUESTIONS_TRIGGER:
            return "repeated_questions"

        # Le seul déclencheur qui parle d'une page NON ENCORE atteinte. Il est
        # donc placé avant `long_dwell` et hors du plancher de dwell des
        # déclencheurs doux : prévenir de formules qu'on lit déjà n'est plus
        # prévenir. Le court temps de lecture exigé évite seulement de parler
        # au milieu d'un défilement rapide.
        if dwell >= ASSISTANT_MATH_AHEAD_DWELL_S and self._math_ahead(page):
            return "math_ahead"

        if dwell >= ASSISTANT_DWELL_TRIGGER_S.get(mode, 150.0):
            return "long_dwell"

        if dwell < _MIN_DWELL_FOR_SOFT_TRIGGERS:
            return None

        if self._get_due_flashcard is not None and not self._flashcard_prompted:
            try:
                card = self._get_due_flashcard()
            except Exception:
                card = None
            if card:
                # Une seule proposition de révision par session.
                self._flashcard_prompted = True
                self._due_card = dict(card)
                return "flashcard_due"

        if self._memory.visits(page) >= ASSISTANT_REVISIT_TRIGGER:
            return "page_revisits"

        try:
            attention = float(self._get_gauges().get("attention", 100.0))
        except (TypeError, ValueError):
            attention = 100.0
        if attention < ASSISTANT_LOW_ATTENTION:
            return "low_attention"

        if _is_math_heavy(self._get_page_text(page) or ""):
            return "hard_page"

        return None

    def _fatigue_detected(self) -> bool:
        """Signal de fatigue, avec son propre réarmement.

        Le compteur avance au moment de la DÉTECTION, pas de l'intervention :
        une décision refusée par le LLM ne doit pas faire reposer la question
        toutes les cinq secondes. Il faut une fenêtre entière de nouvelles
        réponses avant que le signal puisse revenir."""
        answered = self._memory.answers_count()
        if answered - self._fatigue_at_answers < ASSISTANT_FATIGUE_WINDOW:
            return False
        if not detect_answer_fatigue(self._memory.recent_answer_lengths(ASSISTANT_FATIGUE_WINDOW)):
            return False
        self._fatigue_at_answers = answered
        return True

    def _math_ahead(self, page: int) -> bool:
        """La page suivante est dense en maths, la page courante ne l'est pas.

        La deuxième moitié compte autant que la première : annoncer des formules
        à quelqu'un qui en lit déjà n'apprend rien — ce cas-là, c'est `hard_page`."""
        if _is_math_heavy(self._get_page_text(page) or ""):
            return False
        self._next_page_text = self._get_page_text(page + 1) or ""
        return _is_math_heavy(self._next_page_text)


def detect_answer_fatigue(lengths: list[int]) -> bool:
    """Les réponses de l'étudiant rétrécissent d'une question à l'autre.

    Trois conditions, toutes nécessaires : une fenêtre complète, une décroissance
    STRICTE (deux réponses courtes de suite ne sont pas une chute), et une
    dernière réponse retombée sous une fraction de la première. Le plancher
    `ASSISTANT_FATIGUE_MIN_CHARS` écarte celui qui écrit toujours court : on ne
    rétrécit pas ce qui était déjà minuscule."""
    window = list(lengths or [])[-ASSISTANT_FATIGUE_WINDOW:]
    if len(window) < ASSISTANT_FATIGUE_WINDOW:
        return False
    if window[0] < ASSISTANT_FATIGUE_MIN_CHARS:
        return False
    if any(later >= earlier for earlier, later in zip(window, window[1:])):
        return False
    return window[-1] <= window[0] * ASSISTANT_FATIGUE_SHRINK_RATIO


def _is_math_heavy(text: str) -> bool:
    if len(text) < 200:
        return False
    matches = len(_MATH_CHARS_RE.findall(text))
    return (matches / max(1, len(text))) >= _MATH_DENSITY_THRESHOLD
