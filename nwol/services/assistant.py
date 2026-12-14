# services/assistant.py — Réponses de l'assistant (Clikoda) à une question de lecture.
#
# Construit le contexte (texte de page, titre doc/chapitre) puis délègue au LLM.
# `answerer` est injectable -> testable sans Ollama. Le pont vers le transport
# (WebSocket) reste côté serveur : ce module ne connaît ni asyncio ni FastAPI.
from __future__ import annotations

import re
import unicodedata
from typing import Callable

from config import question_types, settings
from config.settings import ASSISTANT_FLASHCARD_POOL, FORCE_QUESTION_TYPE
from core.answers import resolve_expected_choice, same_text
from db.answers import get_recurring_struggles
from db.chapters import get_chapters
from db.documents import get_document as _get_document
from db.flashcards import get_due_flashcards, get_related_flashcards
from db.metacog import ensure_profile
from db.questions import get_question
from db.reader_highlights import get_highlight_quotes
from i18n import t
from llm.ollama_client import (
    answer_user_question_async,
    evaluate_answer_async,
    generate_chapter_summary_async,
    generate_curiosity_hook_async,
    generate_question_async,
    generate_rephrasing_async,
    make_standalone_flashcard_async,
)
from llm.schema_json import CRITERIA
from services import library, llm_models, pdf_rag, selection
from utils.text import fold

__all__ = [
    "build_answer_context",
    "answer_question",
    "chapter_title_for_page",
    "rephrase_page",
    "chapter_recap",
    "curiosity_hook",
    "generate_page_question",
    "resolve_paragraph_mask",
    "resolve_question_zone",
    "evaluate_page_answer",
    "objective_verdict",
    "build_intervention_context",
    "make_flashcard",
]


# Zoom de l'image envoyée au LLM : net pour les formules/figures, tout en gardant
# de la marge sous le plafond d'image du client (page chargée en images sinon
# ignorée puis repli texte). Mesuré ~150 Ko sur un article, cap 500 Ko.
_ASSISTANT_IMAGE_ZOOM = 1.5

# En dessous, le passage masqué est trop court pour être retrouvé de façon fiable
# sur la page (et masquer trois mots n'exige aucun effort de rappel).
_MIN_MASK_CHARS = 40

# Zone visée par une question : bornes de la citation qu'on rend au lecteur.
# Trop courte, elle n'est pas retrouvée sur la page ; trop longue, ce n'est
# plus une zone mais la page (et le prompt demandait 60 à 400 caractères).
_MIN_ZONE_CHARS = 40
_MAX_ZONE_CHARS = 600
# Part minimale des mots du passage LLM qu'une fenêtre de phrases de la page
# doit contenir pour qu'on la retienne à sa place.
_ZONE_SNAP_MIN_OVERLAP = 0.6
_ZONE_SNAP_MAX_SENTENCES = 3
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?;:])\s+")
_WORD_RE = re.compile(r"[^\W\d_]{3,}", re.UNICODE)


def _safe(fn, default):
    """Lecture best-effort : un incident de persistance ne doit jamais casser
    une réponse de l'assistant (le LLM dégrade gracieusement sur un profil vide)."""
    try:
        return fn()
    except Exception:
        return default


def _page_image_paths(doc_id: int, page: int) -> list[str]:
    """Image rendue de la page (zoom modéré) pour la vision LLM, best-effort.

    Le client LLM ignore silencieusement une image trop lourde et se replie sur
    le texte seul si Ollama refuse l'image : aucun risque pour la réponse.

    Un document servi en blocs (fichier de code) n'a rien à montrer au modèle
    que le texte ne dise déjà : on n'y joint pas d'image. Un rendu PDFium de
    code coûte du temps et des tokens de vision pour zéro information.

    Un modèle qui ne lit pas les images (le palier minuscule) n'en reçoit pas
    non plus : le client l'écarterait de toute façon avant l'appel, mais le
    rendu, lui, aurait déjà coûté son temps et tenu le verrou PDFium."""
    if not llm_models.active_profile().supports_images:
        return []
    if _served_as_text_blocks(doc_id, page):
        return []
    if not _safe(lambda: page_needs_image(doc_id, page), True):
        return []
    # Un document marqué lent par PDFium (B5) n'est pas rendu pour le modèle :
    # le rendu tiendrait le verrou moteur ET la file LLM. Le texte suffit.
    path = _safe(lambda: library.render_page(doc_id, page, _ASSISTANT_IMAGE_ZOOM, skip_if_slow=True), None)
    return [path] if path else []


# Caractères qui signent une formule dans le texte extrait : opérateurs et
# relations, flèches, lettres grecques, marques combinantes (accents de LaTeX).
_MATH_CHARS = frozenset("∑∏∫∮√∞≈≠≡≤≥≪≫→←↔⇒⇐⇔↦∈∉∋⊂⊃⊆⊇∪∩∧∨¬∀∃∄∂∇±∓×÷·∘′″‖∥⟨⟩⌊⌋⌈⌉")


def _math_char_ratio(text: str) -> float:
    chars = [c for c in text if not c.isspace()]
    if not chars:
        return 0.0
    math = 0
    for char in chars:
        category = unicodedata.category(char)
        if (
            char in _MATH_CHARS
            or category == "Sm"
            or category.startswith("M")
            or "\u0370" <= char <= "\u03ff"  # grec
        ):
            math += 1
    return math / len(chars)


def page_needs_image(doc_id: int, page: int) -> bool:
    """L'image de la page aide-t-elle le modèle ? (B6, réglages
    `PAGE_IMAGE_*`). Oui pour une page avec peu de texte extrait, une figure
    (images, tracés) ou des formules ; non pour une page de texte, que
    l'extraction rend fidèlement : la réponse arrive plus vite, sans les ~270
    tokens de la vision. Dans le doute (page illisible), oui."""
    text = library.page_text(doc_id, page) or ""
    if len(text.strip()) < settings.PAGE_IMAGE_MIN_TEXT_CHARS:
        return True
    if _math_char_ratio(text) >= settings.PAGE_IMAGE_MATH_CHAR_RATIO:
        return True
    visuals = library.page_visuals(doc_id, page)
    if not visuals or visuals.get("capped"):
        return True
    if visuals.get("image_area_ratio", 0.0) >= settings.PAGE_IMAGE_MIN_FIGURE_AREA:
        return True
    if visuals.get("path_count", 0) >= settings.PAGE_IMAGE_MIN_PATHS:
        return True
    text_objects = visuals.get("text_objects", 0)
    return bool(text_objects) and visuals.get("math_font_objects", 0) / text_objects >= settings.PAGE_IMAGE_MATH_FONT_SHARE


def _served_as_text_blocks(doc_id: int, page: int) -> bool:
    """La page est-elle servie en blocs de texte plutôt qu'en image ?

    `library.page_blocks` renvoie None pour un document raster (PDF) et une
    liste de blocs `code` pour un fichier source."""
    blocks = _safe(lambda: library.page_blocks(doc_id, page), None)
    return bool(blocks)


_RELATED_FLASHCARDS = 3


def _varied_related_flashcards(doc_id: int, limit: int = _RELATED_FLASHCARDS) -> list[dict]:
    """Cartes liées au document, tirées dans un vivier plus large que ce qu'on cite.

    `get_related_flashcards` classe par « chapitre d'abord, puis les plus
    récentes » : sur un cours bien fourni, ce sont éternellement les trois mêmes
    cartes qui accompagnent chaque réponse. On charge donc un vivier et on y tire
    les trois citées, en gardant l'avantage aux plus récentes sans le rendre
    définitif.
    """
    pool = get_related_flashcards(doc_id=doc_id, limit=ASSISTANT_FLASHCARD_POOL)
    if len(pool) <= limit:
        return pool
    weights = [
        max(0.25, selection.decay(selection.age_days(card.get("created_at")), 30.0))
        for card in pool
    ]
    return selection.weighted_sample(pool, weights, limit)


def chapter_title_for_page(doc_id: int, page: int) -> str:
    """Titre du chapitre couvrant `page` (dernier chapitre commençant avant)."""
    best = ""
    for chapter in get_chapters(doc_id):
        try:
            start = int(chapter.get("page_start") or 0)
        except (TypeError, ValueError):
            continue
        if start <= page:
            best = chapter.get("title") or best
    return best


def build_answer_context(
    doc_id: int,
    page: int,
    question: str,
    recent_exchanges: list[dict] | None = None,
    session_gauges: dict | None = None,
    selected_snippets: list[str] | None = None,
    previous_turn: dict | None = None,
) -> dict:
    doc = _get_document(doc_id) or {}
    # Un suivi (« cherche dans tout l'article ») ne porte aucun mot-clé : la
    # recherche emprunte ceux des dernières questions.
    recent_questions = [
        str(item.get("question") or "") for item in (recent_exchanges or [])[-2:]
    ]
    return {
        "user_question": question,
        "page_text": _safe(lambda: library.page_text(doc_id, page), ""),
        "doc_title": doc.get("filename") or "",
        "chapter_title": chapter_title_for_page(doc_id, page),
        "page_number": page,
        "metacog_profile": _safe(ensure_profile, {}),
        "session_gauges": session_gauges or {},
        "related_flashcards": _safe(lambda: _varied_related_flashcards(doc_id), []),
        "recent_exchanges": list(recent_exchanges or []),
        # Dernier échange de la séance (question de Clikoda, correction,
        # reformulation…) : ce à quoi renvoie une question de suivi.
        "previous_turn": previous_turn,
        "selected_snippets": list(selected_snippets or []),
        "user_highlights": _safe(lambda: get_highlight_quotes(doc_id, page=page), []),
        # RAG plein-document : passages pertinents trouvés AILLEURS que sur la page
        # visible (uniquement sur une question de l'étudiant, cf. answer_question).
        "retrieved_passages": _safe(
            lambda: pdf_rag.retrieve(
                doc_id, question, current_page=page, recent_questions=recent_questions,
            ),
            [],
        ),
        # L'étudiant demande explicitement une recherche hors de la page visible :
        # le prompt fait alors primer les passages trouvés ailleurs.
        "whole_document_search": pdf_rag.is_search_request(question),
        "image_paths": _page_image_paths(doc_id, page),
    }


def answer_question(
    doc_id: int,
    page: int,
    question: str,
    on_success: Callable[[dict], None],
    on_error: Callable[[str], None],
    *,
    recent_exchanges: list[dict] | None = None,
    session_gauges: dict | None = None,
    selected_snippets: list[str] | None = None,
    previous_turn: dict | None = None,
    answerer: Callable = answer_user_question_async,
) -> None:
    """Lance la réponse LLM (asynchrone, via callbacks). Non bloquant."""
    answerer(
        build_answer_context(
            doc_id, page, question, recent_exchanges, session_gauges, selected_snippets, previous_turn,
        ),
        on_success,
        on_error,
    )


# Toutes les actions ci-dessous normalisent la sortie en {answer, highlights}
# pour que le transport (WebSocket) reste uniforme.

def _snippets_or_page(doc_id: int, page: int, selected_snippets: list[str] | None) -> str:
    """Le texte sur lequel travaille une commande (reformuler, résumer,
    accrocher) : les extraits joints au contexte quand l'élève en a mis, la
    page sinon. Il a choisi CE passage ; la commande portait sur toute la page.
    Même borne que la page : chaque prompt coupe ce texte comme il la coupait."""
    snippets = [" ".join(str(s or "").split()) for s in selected_snippets or []]
    snippets = [s for s in snippets if s]
    if snippets:
        return "\n\n".join(snippets)
    return library.page_text(doc_id, page)


def rephrase_page(
    doc_id: int,
    page: int,
    on_success: Callable[[dict], None],
    on_error: Callable[[str], None],
    *,
    selected_snippets: list[str] | None = None,
    generator: Callable = generate_rephrasing_async,
) -> None:
    page_text = _snippets_or_page(doc_id, page, selected_snippets)

    def _wrap(result: dict) -> None:
        text = (result.get("rephrased_paragraph") or "").strip()
        note = (result.get("note") or "").strip()
        full = text + (f"\n\n_{note}_" if note else "")
        on_success({"answer": full or "(pas de reformulation)", "highlights": result.get("highlights", [])})

    generator(
        {"paragraph": page_text, "attempt_count": 0, "image_paths": _page_image_paths(doc_id, page)},
        _wrap,
        on_error,
    )


def chapter_recap(
    doc_id: int,
    page: int,
    on_success: Callable[[dict], None],
    on_error: Callable[[str], None],
    *,
    selected_snippets: list[str] | None = None,
    generator: Callable = generate_chapter_summary_async,
) -> None:
    page_text = _snippets_or_page(doc_id, page, selected_snippets)
    context = {
        "chapter_title": chapter_title_for_page(doc_id, page),
        "paragraphs_summary": [page_text[:1500]] if page_text else [],
        "metacog_profile": _safe(ensure_profile, {}),
    }

    def _wrap(result: dict) -> None:
        summary = result.get("chapter_summary") or {}
        text = "\n\n".join(p for p in (summary.get("title", ""), summary.get("overview", "")) if p).strip()
        on_success({"answer": text or "(pas de résumé)", "highlights": []})

    generator(context, _wrap, on_error)


def curiosity_hook(
    doc_id: int,
    page: int,
    on_success: Callable[[dict], None],
    on_error: Callable[[str], None],
    *,
    selected_snippets: list[str] | None = None,
    generator: Callable = generate_curiosity_hook_async,
) -> None:
    doc = _get_document(doc_id) or {}
    page_text = _snippets_or_page(doc_id, page, selected_snippets)

    def _wrap(result: dict) -> None:
        on_success({"answer": (result.get("curiosity_hook") or "").strip() or "(pas de hook)", "highlights": []})

    generator(
        doc.get("filename") or "",
        chapter_title_for_page(doc_id, page),
        "",
        page_text[:1500],
        _safe(ensure_profile, {}),
        _wrap,
        on_error,
    )


# Boucle Q&R guidée : génère une question sur la page, puis évalue la réponse.
# Version autoportante (LLM direct), sans la persistance/session du companion.

def generate_page_question(
    doc_id: int,
    page: int,
    on_success: Callable[[dict], None],
    on_error: Callable[[str], None],
    *,
    session_gauges: dict | None = None,
    recent_question_types: list[str] | None = None,
    history: list[dict] | None = None,
    selected_snippets: list[str] | None = None,
    generator: Callable = generate_question_async,
) -> None:
    doc = _get_document(doc_id) or {}
    context = {
        "paragraph": library.page_text(doc_id, page),
        "doc_title": doc.get("filename") or "",
        "chapter_title": chapter_title_for_page(doc_id, page),
        # La question sera rejouée par le quiz : elle doit tenir sans le document.
        "standalone": True,
        "metacog_profile": _safe(ensure_profile, {}),
        "session_gauges": session_gauges or {},
        # Q&R déjà jouées DANS cette session : le prompt sait s'y référer
        # ("tu avais dit plus tôt que...") et éviter de reposer la même chose.
        "history": list(history or []),
        # Anti-répétition + pilotage par jauges faibles (cf. _question_adaptation) :
        # avec recent_question_types fourni et preferred_question_type laissé vide,
        # le prompt choisit le type le plus utile et évite de répéter les récents.
        "recent_question_types": list(recent_question_types or []),
        # Levier de mise au point : force un type pour vérifier son rendu de bout
        # en bout (vide en usage normal, cf. config/settings.FORCE_QUESTION_TYPE).
        "preferred_question_type": FORCE_QUESTION_TYPE,
        "past_struggles": _safe(lambda: get_recurring_struggles(doc_id=doc_id), []),
        "user_highlights": _safe(lambda: get_highlight_quotes(doc_id, page=page), []),
        # Extraits joints au contexte : la question porte sur eux en priorité.
        # La page reste le texte de référence (zone, masque, question autonome).
        "selected_snippets": list(selected_snippets or []),
        "image_paths": _page_image_paths(doc_id, page),
    }
    generator(context, on_success, on_error)


def resolve_paragraph_mask(doc_id: int, page: int, mask: dict | None, excerpt: str = "") -> dict | None:
    """Transforme le masque du LLM en citation affichable.

    L'UI localise un passage par sa **citation** (même chemin que les
    surlignages : `library.search_page`) ; c'est ici qu'on la choisit, pour que
    le routeur WS n'ait plus qu'à transporter. Renvoie None si le masque est
    absent ou intraduisible.

    Le passage que le modèle RECOPIE (`excerpt`, son `source_excerpt`) passe
    avant ses indices de caractères : mesuré sur gemma4, les indices tombent
    à côté (« …nd everyday life. Bayes' theorem… » caché, la réponse restée
    lisible et cadrée par la zone de la question), la recopie, elle, est
    exacte. Les indices ne servent plus que de repli, élargis au mot entier."""
    if not isinstance(mask, dict) or not mask.get("enabled"):
        return None
    text = library.page_text(doc_id, page) or ""
    placeholder = (mask.get("placeholder") or "").strip()
    quote = _snap_excerpt_to_page(excerpt, text) if excerpt else None
    if quote is None:
        try:
            start = int(mask.get("start_char", 0))
            end = int(mask.get("end_char", 0))
        except (TypeError, ValueError):
            return None
        quote = " ".join(_widen_to_words(text, start, end).split())
    if len(quote) < _MIN_MASK_CHARS:
        return None
    return {"quote": quote, "placeholder": placeholder}


def _widen_to_words(text: str, start: int, end: int) -> str:
    """Tranche `text[start:end]` élargie aux mots entiers : un « nd everyday »
    coupé ne se retrouve pas toujours sur la page, et laisse lisible la moitié
    d'un mot."""
    start, end = max(0, start), min(len(text), end)
    if start >= end:
        return ""
    while start > 0 and not text[start - 1].isspace():
        start -= 1
    while end < len(text) and not text[end].isspace():
        end += 1
    return text[start:end]


def resolve_question_zone(doc_id: int, page: int, result: dict | None) -> dict | None:
    """Zone précise de la page visée par une question → citation localisable.

    Le LLM recopie le passage sur lequel porte sa question (`source_excerpt`).
    Le lecteur, lui, cadre une zone à partir d'une CITATION qu'il retrouve sur la
    page (`library.search_page`, même chemin que les surlignages et le masque).
    Entre les deux : on vérifie que la citation est bien dans le texte de la
    page — un modèle « recopie » parfois de mémoire — et, sinon, on la recale sur
    la fenêtre de phrases de la page qui lui ressemble le plus. Sans passage
    exploitable, le passage masqué d'un rappel libre fait zone ; sans lui,
    None : le lecteur se rabat sur le haut de la page."""
    result = result or {}
    text = library.page_text(doc_id, page) or ""
    excerpt = str(result.get("source_excerpt") or "")
    quote = _snap_excerpt_to_page(excerpt, text)
    if quote is None:
        mask = resolve_paragraph_mask(doc_id, page, result.get("paragraph_mask"), excerpt)
        quote = mask["quote"] if mask else None
    if not quote:
        return None
    return {"quote": _cut_at_word(quote, _MAX_ZONE_CHARS)}


def _snap_excerpt_to_page(excerpt: str, page_text: str) -> str | None:
    """Ramène le passage recopié par le LLM à une sous-chaîne réelle de la page."""
    excerpt = " ".join(excerpt.split())
    flat = " ".join(page_text.split())
    if len(excerpt) < _MIN_ZONE_CHARS or not flat:
        return None
    index = flat.lower().find(excerpt.lower())
    if index >= 0:
        # Les caractères de la page, pas ceux du modèle : la recherche PDFium
        # ne tolère que la casse.
        return flat[index:index + len(excerpt)]
    wanted = set(_WORD_RE.findall(fold(excerpt)))
    if not wanted:
        return None
    sentences = [s for s in _SENTENCE_SPLIT_RE.split(flat) if s.strip()]
    best: tuple[float, str] | None = None
    for start in range(len(sentences)):
        for width in range(1, _ZONE_SNAP_MAX_SENTENCES + 1):
            window = " ".join(sentences[start:start + width])
            if len(window) > 2.5 * len(excerpt) + 80:
                break
            found = set(_WORD_RE.findall(fold(window)))
            if not found:
                continue
            common = len(wanted & found)
            recall = common / len(wanted)
            if recall < _ZONE_SNAP_MIN_OVERLAP:
                continue
            # La précision départage : à mots retrouvés égaux, la fenêtre la
            # plus serrée l'emporte — une zone, pas trois phrases pour une.
            score = recall + 0.5 * (common / len(found))
            if best is None or score > best[0]:
                best = (score, window)
    if best is None or len(best[1]) < _MIN_ZONE_CHARS:
        return None
    return best[1]


def _cut_at_word(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text.rfind(" ", 0, limit)
    return text[: cut if cut > limit // 2 else limit].rstrip()


def evaluate_page_answer(
    doc_id: int,
    page: int,
    question: str,
    answer: str,
    on_success: Callable[[dict], None],
    on_error: Callable[[str], None],
    *,
    question_type: str = "",
    question_id: int | None = None,
    history: list[dict] | None = None,
    evaluator: Callable = evaluate_answer_async,
    prepared: dict | None = None,
) -> None:
    """Corrige une réponse : verdict objectif quand il existe, LLM sinon.

    La question générée porte sa réponse canonique et ses propositions ; elles
    sont relues ici (`question_id`) pour deux raisons. D'abord le LLM corrige en
    les voyant, au lieu de redéduire la vérité du paragraphe. Ensuite, quand la
    correction ne demande aucun jugement — un QCM, une remise en ordre — le
    verdict est calculé ici et s'impose : le LLM ne garde que le commentaire,
    les signaux et les surlignages.

    `prepared` : l'explication et la carte écrites avec la question (B7). Un QCM
    qui les a est corrigé ici, tout de suite, sans aucun appel au modèle."""
    stored = _stored_question(question_id)
    expected_answer = str(stored.get("answer") or "").strip()
    choices = stored.get("choices") or []
    qtype = question_type or str(stored.get("question_type") or "")
    local = _local_qcm_evaluation(qtype, answer, expected_answer, choices, prepared)
    if local is not None:
        on_success(local)
        return

    question_block: dict = {"question": question, "question_type": qtype}
    if expected_answer:
        question_block["expected_answer"] = expected_answer
    if choices:
        question_block["choices"] = choices

    verdict = objective_verdict(qtype, answer, expected_answer, choices)
    context = {
        # Le type conditionne la correction (ordre exact d'un « ordering »,
        # contrainte d'un « teach_back »…) ET la dimension de jauge appuyée dans
        # metacog_signals : sans lui, le prompt d'évaluation corrigeait à l'aveugle.
        "question": question_block,
        "user_answer": answer,
        "paragraph": library.page_text(doc_id, page),
        "metacog_profile": _safe(ensure_profile, {}),
        # Réponses précédentes de la session : le prompt d'évaluation sait les
        # citer pour relier une erreur à ce que l'étudiant avait déjà compris.
        "history": list(history or []),
        "past_struggles": _safe(lambda: get_recurring_struggles(doc_id=doc_id), []),
        "image_paths": _page_image_paths(doc_id, page),
        "objective_verdict": verdict,
    }

    def _settled(evaluation: dict) -> None:
        # Le verdict objectif est déjà annoncé au LLM (feedback cohérent) ; on le
        # réimpose ici car une hallucination ne doit pas pouvoir valider un
        # mauvais choix — ni invalider le bon.
        if verdict:
            evaluation["verdict"] = verdict
            if verdict != "incorrect":
                evaluation["hint"] = ""
            if verdict != "partial":
                evaluation["completion"] = ""
        # Question réflexive : pas de mauvaise réponse. Le prompt le dit, mais un
        # « incorrect » qui passerait relancerait le verrou du lecteur sur une
        # réflexion sincère : la règle est tenue ici.
        if question_types.no_wrong_answer(qtype):
            if evaluation.get("verdict") == "incorrect":
                evaluation["verdict"] = "partial"
            evaluation["hint"] = ""
            evaluation["completion"] = ""
            evaluation["no_wrong_answer"] = True
        on_success(evaluation)

    evaluator(context, _settled, on_error)


def _local_qcm_evaluation(
    question_type: str, answer: str, expected_answer: str, choices: list[str], prepared: dict | None
) -> dict | None:
    """La correction d'un QCM sans le modèle (B7), ou None s'il faut le modèle.

    Le verdict est certain (`objective_verdict`) ; le commentaire est
    l'explication écrite avec la question, précédée de la bonne réponse quand
    l'élève s'est trompé ; la carte proposée suit la politique habituelle des
    cartes automatiques. Les jauges bougent par le verdict seul (signaux nuls) :
    c'est lui qui porte la cible de chaque jauge (`metacog.gauges`)."""
    explanation = str((prepared or {}).get("explanation") or "").strip()
    if question_type != "qcm" or not explanation:
        return None
    verdict = objective_verdict(question_type, answer, expected_answer, choices)
    if not verdict:
        return None
    feedback = explanation
    if verdict == "incorrect":
        right = resolve_expected_choice(expected_answer, choices)
        feedback = f"{t('qa.right_choice_was', answer=right)} {explanation}"
    return {
        "verdict": verdict,
        "feedback": feedback,
        "completion": "",
        "hint": "",
        "metacog_signals": dict.fromkeys(CRITERIA, 0.0),
        "curiosity_signals": {},
        "creativity_signals": {},
        "answer_to_user_question": None,
        "flashcard": (prepared or {}).get("flashcard"),
        "highlights": [],
        "corrected_locally": True,
    }


def _stored_question(question_id: int | None) -> dict:
    if question_id is None:
        return {}
    return _safe(lambda: get_question(int(question_id)), None) or {}


def objective_verdict(
    question_type: str, answer: str, expected_answer: str, choices: list[str]
) -> str:
    """Verdict certain, ou "" si le type ou les données ne le permettent pas.

    Renvoyer "" est le cas normal : la plupart des types demandent un jugement.
    On ne tranche que là où il n'y a rien à juger — et seulement si la réponse
    attendue est bien reliable aux propositions stockées."""
    if question_type == "qcm":
        expected = resolve_expected_choice(expected_answer, choices)
        if not expected:
            return ""
        return "correct" if same_text(answer, expected) else "incorrect"
    if question_type == "ordering":
        steps = [str(c).strip() for c in choices if str(c).strip()]
        if len(steps) < 2:
            return ""
        given = _parse_ordered_steps(answer, steps)
        if given is None:
            return ""
        if given == steps:
            return "correct"
        # Deux étapes voisines permuées : la séquence est comprise, l'ordre non.
        return "partial" if _is_adjacent_swap(given, steps) else "incorrect"
    return ""


def _parse_ordered_steps(answer: str, steps: list[str]) -> list[str] | None:
    """Séquence répondue, ramenée aux étapes connues ("1. Poser…" -> "Poser…")."""
    lines = [re.sub(r"^\s*\d+\s*[.)\-]\s*", "", line).strip() for line in (answer or "").splitlines()]
    lines = [line for line in lines if line]
    if len(lines) != len(steps):
        return None
    resolved: list[str] = []
    for line in lines:
        match = next((s for s in steps if same_text(s, line)), "")
        if not match:
            return None
        resolved.append(match)
    return resolved if len(set(resolved)) == len(steps) else None


def _is_adjacent_swap(given: list[str], expected: list[str]) -> bool:
    wrong = [i for i, value in enumerate(given) if value != expected[i]]
    if len(wrong) != 2 or wrong[1] - wrong[0] != 1:
        return False
    first, second = wrong
    return given[first] == expected[second] and given[second] == expected[first]


def build_intervention_context(
    doc_id: int,
    page: int,
    *,
    trigger: str,
    dwell_s: float,
    visits: int,
    questions_on_page: int,
    mode: str,
    gauges: dict | None = None,
    due_flashcard_front: str = "",
    next_page_text: str = "",
    answer_lengths: list[int] | None = None,
) -> dict:
    """Contexte d'une décision d'intervention autonome.

    `trigger` est **décidé par `services/intervention.py`** (seuils de
    `config/settings.py`) : cette fonction ne fait qu'habiller le signal reçu avec
    le texte de page et les surlignages. Ne pas y remettre de cascade de seuils —
    ce fut la cause d'une politique dupliquée entre les deux UI.
    Synchrone (lectures DB + texte de page) : à appeler hors de la boucle asyncio
    (executor)."""
    gauges = gauges or {}
    page_text = library.page_text(doc_id, page) or ""
    due_front = due_flashcard_front or ""
    if not due_front:
        due = _safe(lambda: get_due_flashcards(doc_id=doc_id, limit=1), [])
        due_front = (due[0].get("front") if due else "") or ""

    return {
        "trigger": trigger,
        "page": page,
        "page_text": page_text[:2500],
        "dwell_s": round(float(dwell_s), 1),
        "visits": int(visits),
        "user_questions_on_page": int(questions_on_page),
        "gauges": gauges,
        "mode": mode,
        "due_flashcard_front": due_front,
        # Page SUIVANTE (signal « formules à venir ») : elle n'est pas encore à
        # l'écran, donc elle informe le message et jamais les surlignages.
        "next_page_text": str(next_page_text or "")[:1200],
        # Longueurs des dernières réponses (signal de fatigue) : de quoi dire
        # ce qu'on a observé plutôt qu'un vague « tu sembles fatigué ».
        "answer_lengths": [int(n) for n in (answer_lengths or [])],
        "user_highlights": _safe(lambda: get_highlight_quotes(doc_id, page=page), []),
    }


def propose_selection_cards(
    doc_id: int,
    quote: str,
    on_success: Callable[[list[dict]], None],
    on_error: Callable[[str], None],
    *,
    generator: Callable | None = None,
) -> None:
    """« Clikoda propose » sur une sélection (B8) : une à trois cartes, que
    l'élève relit et modifie avant de les garder. Rien n'est enregistré ici."""
    from llm.ollama_client import make_selection_flashcards_async

    doc = _safe(lambda: _get_document(doc_id), None) or {}
    context = {
        "quote": (quote or "")[: settings.SELECTION_CARD_QUOTE_MAX_CHARS],
        "doc_title": str(doc.get("title") or doc.get("filename") or ""),
    }
    (generator or make_selection_flashcards_async)(context, on_success, on_error)


def make_flashcard(
    doc_id: int,
    page: int,
    front: str,
    back: str,
    on_success: Callable[[dict], None],
    on_error: Callable[[str], None],
    *,
    generator: Callable = make_standalone_flashcard_async,
) -> None:
    """Réécrit un échange (recto/verso bruts) en flashcard autoportante via le LLM.

    Le paragraphe de la page sert de contexte pour remplacer toute référence au
    document (« selon ce texte ») par le concept précis. Non bloquant (callbacks).
    """
    context = {
        "front": front or "",
        "back": back or "",
        "paragraph": _safe(lambda: library.page_text(doc_id, page), "") or "",
    }
    generator(context, on_success, on_error)
