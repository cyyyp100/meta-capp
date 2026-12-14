# llm/schema_json.py — Validation stricte des JSON LLM
from __future__ import annotations

import ast
import json
import logging
import re
import string
import unicodedata
from typing import Any

from config import question_types, settings
from config.settings import DOCUMENT_SUMMARY_MAX_CHARS, INTENSIVE_UNITS_PER_PAGE_MAX, LANGUAGE_SCRIPTS
from config.subjects import (
    FALLBACK_SUBJECT,
    canonical_subject,
    detect_language,
    is_generic_language,
    subject_token,
)
from core.answers import resolve_expected_choice
from core.math_text import LATEX_COMMANDS, repair_common_inline_math_artifacts
from i18n import t
from metacog.reflection import normalize_meta_cognition_questions
from utils.tags import normalize_document_keywords, normalize_flashcard_tags

logger = logging.getLogger("LLM.schema")

CRITERIA = (
    "attention",
    "context_comprehension",
    "creativity",
    "retention",
    "curiosity",
    "meta_cognition",
)

# Grille des types : registre canonique (config/question_types.py), jamais recopiée.
QUESTION_TYPES = question_types.KEYS

_QUESTION_TYPE_ALIASES = question_types.alias_map()

# Fragments caractéristiques des questions génériques émises par le LLM
# quand il n'a pas de contexte suffisant pour générer une question ancrée.
_GENERIC_QUESTION_FRAGMENTS: tuple[str, ...] = (
    "la relation ou les données du passage",
    "les données du passage à un cas",
    "du passage à un cas simple",
    "appliquerais-tu la relation",
)


def _is_generic_question(text: str) -> bool:
    t = text.lower()
    return any(frag in t for frag in _GENERIC_QUESTION_FRAGMENTS)


def parse_question(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if isinstance(data, list):
        data = next((item for item in data if isinstance(item, dict)), None)
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("question"), dict):
        data = data["question"]
    elif isinstance(data.get("questions"), list):
        first_question = next((item for item in data["questions"] if isinstance(item, dict)), None)
        if first_question is not None:
            data = first_question

    question_type = _normalize_question_type(data.get("question_type"))
    question = _coerce_text(data.get("question", data.get("prompt")))
    choices = _coerce_str_list(
        data.get("choices", data.get("options", data.get("propositions")))
    )
    expected_answer = _coerce_text(
        data.get("expected_answer", data.get("expectedAnswer", data.get("answer")))
    )
    session_hint = _coerce_text(
        data.get(
            "session_hint",
            data.get("adaptive_hint", data.get("pause_suggestion", "")),
        )
    )
    source_block_id = _coerce_text(
        data.get("source_block_id", data.get("source_id", data.get("block_id", "")))
    )
    # Passage précis visé par la question, recopié du paragraphe : sert au
    # lecteur pour cadrer la zone à l'écran. Facultatif — sa localisation est
    # revalidée contre le texte de la page par le service (resolve_question_zone).
    source_excerpt = _coerce_text(
        data.get("source_excerpt", data.get("source_quote", data.get("excerpt", "")))
    )
    paragraph_mask = _parse_paragraph_mask(data.get("paragraph_mask"))

    evaluation_criteria = _coerce_str_list(
        data.get("evaluation_criteria", data.get("criteria", data.get("criteres", [])))
    )

    choices = [choice.strip() for choice in choices if choice.strip()]

    if question_type not in QUESTION_TYPES:
        question_type = "qcm" if len(choices) >= 3 else "open"
    if not _non_empty_str(question) or not _non_empty_str(expected_answer):
        return None
    if not evaluation_criteria:
        evaluation_criteria = [t("qa.criteria_faithful")]
    # gemma4 envoie des choices même pour les questions à réponse libre → on
    # normalise. Seuls qcm (propositions), ordering (étapes dans l'ordre correct)
    # et estimation (ordres de grandeur, facultatifs) en portent de signifiants.
    if not question_types.allows_choices(question_type):
        choices = []
    else:
        minimum, maximum = question_types.choice_bounds(question_type)
        if len(choices) < minimum:
            # Un ordering sans ses étapes n'est pas jouable : on rejette pour
            # laisser la régénération repasser. Un QCM non plus (contrat existant).
            if question_types.requires_choices(question_type) or question_type == "qcm":
                return None
            choices = []
        else:
            choices = choices[:maximum]
    if paragraph_mask is None:
        return None
    # "recall" repose sur le masquage du passage : sans masque exploitable, la
    # question serait répondable en relisant le paragraphe.
    if question_type == "recall" and not paragraph_mask.get("enabled"):
        return None

    question_clean = repair_common_inline_math_artifacts(question.strip())
    if _is_generic_question(question_clean):
        logger.debug("Question générique rejetée : %.120s", question_clean)
        return None

    clean_choices = [repair_common_inline_math_artifacts(choice.strip()) for choice in choices]
    clean_expected = repair_common_inline_math_artifacts(expected_answer.strip())
    explanation, flashcard = "", None
    if question_type == "qcm":
        # Un QCM se corrige sans le modèle (B7) : sa bonne réponse doit être
        # l'une des propositions, sinon la question est écartée.
        if not resolve_expected_choice(clean_expected, clean_choices):
            logger.debug("QCM écarté : bonne réponse hors des propositions (%.80s)", clean_expected)
            return None
        explanation, flashcard = _qcm_correction(data)

    return {
        "question_type": question_type,
        "question": question_clean,
        "choices": clean_choices,
        "expected_answer": clean_expected,
        # Correction préparée d'un QCM (B7) : vide pour les autres types, et
        # pour un QCM dont le modèle ne l'a pas écrite (le modèle corrige alors).
        "explanation": explanation,
        "flashcard": flashcard,
        "evaluation_criteria": [
            repair_common_inline_math_artifacts(item.strip())
            for item in evaluation_criteria
            if item.strip()
        ],
        "session_hint": session_hint.strip() if isinstance(session_hint, str) else "",
        "source_block_id": source_block_id.strip() if isinstance(source_block_id, str) else "",
        "source_excerpt": (
            " ".join(source_excerpt.split()) if isinstance(source_excerpt, str) else ""
        ),
        "paragraph_mask": paragraph_mask,
    }


def _qcm_correction(data: dict) -> tuple[str, dict | None]:
    """L'explication et la carte d'un QCM, écrites avec la question (B7).

    Sorties du modèle, donc bornées : l'explication est coupée à
    `QUESTION_EXPLANATION_MAX_CHARS` ; une carte dont un côté dépasse
    `QUESTION_FLASHCARD_MAX_CHARS` est écartée. Jamais de HTML ici : le
    frontend les affiche par `MathText`, échappées."""
    explanation = _coerce_text(data.get("explanation", data.get("explication", "")))
    explanation = " ".join(explanation.split()) if isinstance(explanation, str) else ""
    if len(explanation) > settings.QUESTION_EXPLANATION_MAX_CHARS:
        explanation = explanation[: settings.QUESTION_EXPLANATION_MAX_CHARS].rsplit(" ", 1)[0] + "…"
    explanation = repair_common_inline_math_artifacts(explanation)
    card = data.get("flashcard")
    flashcard = parse_flashcard(card) if isinstance(card, dict) else None
    if flashcard and max(len(flashcard["front"]), len(flashcard["back"])) > settings.QUESTION_FLASHCARD_MAX_CHARS:
        flashcard = None
    return explanation, flashcard


def _normalize_question_type(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    token = _normalize_question_type_token(value)
    if token in QUESTION_TYPES:
        return token
    return _QUESTION_TYPE_ALIASES.get(token)


def _normalize_question_type_token(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    without_accents = "".join(
        char for char in normalized if not unicodedata.combining(char)
    )
    return re.sub(r"[^a-z0-9]+", "_", without_accents.lower()).strip("_")


def parse_evaluation(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    for key in ("evaluation", "answer_evaluation", "answerEvaluation", "result"):
        if isinstance(data.get(key), dict):
            data = data[key]
            break

    verdict = _normalize_verdict(
        data.get("verdict", data.get("grade", data.get("status", data.get("result"))))
    )
    if verdict is None:
        verdict = _verdict_from_score(data.get("score", data.get("completion_score")))
    if verdict is None and isinstance(data.get("is_correct"), bool):
        verdict = "correct" if data["is_correct"] else "incorrect"
    if verdict is None:
        return None
    feedback = _coerce_text(
        data.get("feedback", data.get("comment", data.get("explanation", "")))
    )
    completion_raw = data.get("completion", "")
    hint_raw = data.get("hint", "")
    completion_value = _coerce_text(completion_raw)
    hint_value = _coerce_text(hint_raw)
    if feedback is None or completion_value is None or hint_value is None:
        return None
    if not feedback.strip():
        feedback = {
            "correct": "Réponse acceptée.",
            "partial": "Réponse partielle : il manque une précision.",
            "incorrect": "Réponse insuffisante pour valider ce point.",
        }[verdict]

    signals = data.get("metacog_signals")
    analysis = data.get("analysis") if isinstance(data.get("analysis"), dict) else {}
    if not isinstance(signals, dict) and analysis:
        signals = {
            "attention": analysis.get("attentionDelta", analysis.get("attention_delta", 0.0)),
            "curiosity": analysis.get("curiosityDelta", analysis.get("curiosity_delta", 0.0)),
            "creativity": analysis.get("creativityDelta", analysis.get("creativity_delta", 0.0)),
            "context_comprehension": 0.0,
            "retention": 0.0,
            "meta_cognition": 0.0,
        }
    if not isinstance(signals, dict):
        signals = {}
    normalized_signals = {}
    for criterion in CRITERIA:
        value = _number_value(signals.get(criterion, 0.0))
        normalized_signals[criterion] = _clamp(float(value if value is not None else 0.0), -2.0, 2.0)

    flashcard = data.get("flashcard")
    if flashcard in (None, False, "", {}):
        flashcard = None
    else:
        flashcard = parse_flashcard(flashcard)

    curiosity_signals = _parse_curiosity_signals(
        data.get("curiosity_signals")
        or data.get("curiositySignals")
        or analysis.get("curiositySignals")
        or analysis.get("curiosity_signals")
        or {}
    )
    creativity_signals = _parse_creativity_signals(
        data.get("creativity_signals")
        or data.get("creativitySignals")
        or analysis.get("creativitySignals")
        or analysis.get("creativity_signals")
        or {}
    )
    answer_to_user_question = data.get("answer_to_user_question", data.get("answerToUserQuestion"))
    answer_to_user_question = _coerce_text(answer_to_user_question)
    completion = completion_value.strip() if verdict == "partial" else ""
    hint = hint_value.strip() if verdict == "incorrect" else ""

    return {
        "verdict": verdict,
        "feedback": feedback.strip(),
        "completion": completion,
        "hint": hint,
        "metacog_signals": normalized_signals,
        "curiosity_signals": curiosity_signals,
        "creativity_signals": creativity_signals,
        "answer_to_user_question": answer_to_user_question.strip() if isinstance(answer_to_user_question, str) and answer_to_user_question.strip() else None,
        "flashcard": flashcard,
        "highlights": parse_highlights(data),
    }


def parse_follow_up(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None

    answer = _coerce_text(data.get("answer", data.get("response", data.get("réponse"))))
    if not _non_empty_str(answer):
        return None

    signals = data.get("metacog_signals")
    if not isinstance(signals, dict):
        signals = {}
    normalized_signals = {}
    for criterion in CRITERIA:
        value = _number_value(signals.get(criterion, 0.0))
        normalized_signals[criterion] = _clamp(float(value if value is not None else 0.0), -2.0, 2.0)
    normalized_signals["curiosity"] = max(1.0, normalized_signals["curiosity"])
    normalized_signals["meta_cognition"] = 0.0

    curiosity_signals = _parse_curiosity_signals(
        data.get("curiosity_signals")
        or data.get("curiositySignals")
        or {}
    )
    curiosity_signals["asked_follow_up_question"] = True

    return {
        "answer": answer.strip(),
        "metacog_signals": normalized_signals,
        "curiosity_signals": curiosity_signals,
        "highlights": parse_highlights(data),
    }


def parse_intervention(raw: str | dict) -> dict | None:
    """Décision d'intervention autonome de l'assistant bulle."""
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None

    should = data.get("should_intervene", data.get("shouldIntervene"))
    if isinstance(should, str):
        should = should.strip().lower() in {"true", "1", "yes", "oui"}
    should = bool(should)

    kind = str(data.get("kind") or "").strip().lower()
    if kind not in {"offer_help", "ask_question", "suggest_pause", "rephrase_offer", "review_flashcard"}:
        kind = "offer_help"

    message = _coerce_text(data.get("message")) or ""
    question = _coerce_text(data.get("question")) or ""

    if should and not message.strip() and not question.strip():
        # Une intervention sans contenu n'a pas de sens : ne pas déranger.
        should = False

    return {
        "should_intervene": should,
        "kind": kind,
        "message": message.strip(),
        "question": question.strip(),
        "highlights": parse_highlights(data),
    }


def parse_rephrasing(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    rephrased = data.get("rephrased_paragraph") or data.get("reformulation") or data.get("text") or ""
    if not _non_empty_str(rephrased):
        return None
    return {
        "rephrasing_angle": (data.get("rephrasing_angle") or data.get("angle") or "").strip(),
        "rephrased_paragraph": rephrased.strip(),
        "note": (data.get("note") or "").strip(),
        "highlights": parse_highlights(data),
    }


def parse_session_summary(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    summary = data.get("session_summary")
    if not isinstance(summary, dict):
        summary = data

    int_fields = ("duration_s", "paragraphs_read", "flashcards_created", "rephrasings_count")
    parsed_ints: dict[str, int] = {}
    for field in int_fields:
        value = _int_value(summary.get(field, 0))
        if value is None or value < 0:
            return None
        parsed_ints[field] = value

    success_rate = _number_value(summary.get("success_rate", summary.get("successRate", 0.0)))
    if success_rate is None:
        return None
    if success_rate > 1.0:
        success_rate = success_rate / 100.0
    qualitative_summary = _coerce_text(
        summary.get("qualitative_summary", summary.get("summary", summary.get("overview")))
    )
    if not _non_empty_str(qualitative_summary):
        return None
    questions = _coerce_str_list(
        summary.get("metacognitive_questions", summary.get("questions", []))
    )
    questions = normalize_meta_cognition_questions(questions)
    if len(questions) != 3:
        return None

    return {
        "session_summary": {
            "duration_s": parsed_ints["duration_s"],
            "paragraphs_read": parsed_ints["paragraphs_read"],
            "flashcards_created": parsed_ints["flashcards_created"],
            "rephrasings_count": parsed_ints["rephrasings_count"],
            "success_rate": _clamp(float(success_rate), 0.0, 1.0),
            "qualitative_summary": qualitative_summary.strip(),
            "metacognitive_questions": questions,
        }
    }


def parse_meta_cognition_analysis(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("analysis"), dict):
        data = data["analysis"]

    raw_delta = data.get("score_delta", data.get("scoreDelta"))
    delta = _number_value(raw_delta)
    if delta is None:
        delta = 0.0
    raw_score = data.get("score", 50.0)
    score = _number_value(raw_score)
    if score is None:
        score = 50.0
    reasoning = _coerce_text(data.get("reasoning", data.get("rationale", "")))
    if reasoning is None:
        reasoning = ""

    signals = data.get("detected_signals", data.get("detectedSignals"))
    if not isinstance(signals, dict):
        signals = {}
    parsed_signals = {
        "awareness_of_difficulties": _clamp(float(_number_value(_signal_value(signals, "awareness_of_difficulties", "awarenessOfDifficulties")) or 0.0), 0.0, 1.0),
        "strategy_identification": _clamp(float(_number_value(_signal_value(signals, "strategy_identification", "strategyIdentification")) or 0.0), 0.0, 1.0),
        "self_evaluation": _clamp(float(_number_value(_signal_value(signals, "self_evaluation", "selfEvaluation")) or 0.0), 0.0, 1.0),
        "specificity": _clamp(float(_number_value(_signal_value(signals, "specificity")) or 0.0), 0.0, 1.0),
        "honesty_or_depth": _clamp(float(_number_value(_signal_value(signals, "honesty_or_depth", "honestyOrDepth")) or 0.0), 0.0, 1.0),
    }

    return {
        "score_delta": _clamp(float(delta), -20.0, 20.0),
        "score": _clamp(float(score), 0.0, 100.0),
        "reasoning": reasoning.strip(),
        "detected_signals": parsed_signals,
    }


def parse_profile_analysis(raw: str | dict) -> dict | None:
    """Analyse générale de l'apprenant : {"analysis": "texte"} (item profil)."""
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    analysis = _coerce_text(data.get("analysis", data.get("summary", data.get("text"))))
    if not _non_empty_str(analysis):
        return None
    return {"analysis": analysis.strip()}


def parse_chapter_summary(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    summary = data.get("chapter_summary")
    if not isinstance(summary, dict):
        summary = data

    title = _coerce_text(summary.get("title", ""))
    overview = _coerce_text(summary.get("overview", summary.get("summary", "")))
    recap = summary.get("recap_qa", summary.get("recap", summary.get("qa", [])))
    if not isinstance(title, str) or not _non_empty_str(overview):
        return None
    if not isinstance(recap, list):
        return None

    parsed_recap = []
    for item in recap[:3]:
        if not isinstance(item, dict):
            continue
        question = _coerce_text(item.get("question", item.get("q")))
        answer = _coerce_text(item.get("answer", item.get("a")))
        if not _non_empty_str(question) or not _non_empty_str(answer):
            continue
        parsed_recap.append({
            "question": question.strip(),
            "answer": answer.strip(),
        })
    while len(parsed_recap) < 3:
        idx = len(parsed_recap) + 1
        parsed_recap.append({
            "question": f"Quel point clé retenir ({idx}) ?",
            "answer": overview.strip(),
        })

    return {
        "chapter_summary": {
            "title": title.strip(),
            "overview": overview.strip(),
            "recap_qa": parsed_recap,
        }
    }


def parse_curiosity_hook(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    curiosity_hook = _coerce_text(
        data.get("curiosity_hook", data.get("hook", data.get("message")))
    )
    if not _non_empty_str(curiosity_hook):
        return None
    tone = _normalize_curiosity_tone(data.get("tone"))
    if tone not in {"calm", "intriguing", "concrete", "playful"}:
        tone = "concrete"
    link_with_chapter = _coerce_text(
        data.get("link_with_chapter", data.get("linkWithChapter", ""))
    )
    if link_with_chapter is None:
        link_with_chapter = ""
    accessibility = _number_value(
        data.get("estimated_accessibility", data.get("estimatedAccessibility", 0.6))
    )
    if accessibility is None:
        accessibility = 0.6
    if accessibility > 1.0:
        accessibility = accessibility / 100.0
    return {
        "curiosity_hook": curiosity_hook.strip(),
        "tone": tone,
        "link_with_chapter": link_with_chapter.strip(),
        "estimated_accessibility": _clamp(float(accessibility), 0.0, 1.0),
    }


def parse_quiz_session_analysis(raw: str | dict) -> dict | None:
    """Texte d'analyse d'une session de quiz. Le reste du bilan (cours à renforcer,
    matières faibles) est calculé par `services.quiz`, pas demandé au LLM."""
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    analysis = data.get("analysis")
    if not isinstance(analysis, str) or not analysis.strip():
        return None
    return {"analysis": analysis.strip()}


def parse_quiz_distractors(raw: str | dict) -> dict | None:
    """Parse la sortie batch des distracteurs de QCM.

    Renvoie ``{question_id: {"answer": str, "distractors": [3 str]}}``. Les items
    sans 3 distracteurs non vides sont ignorés (le service repliera sur la question).
    """
    data = _load_json(raw)
    if isinstance(data, dict):
        items = data.get("items", data.get("questions", data.get("results")))
        if items is None and "distractors" in data:
            items = [data]
    elif isinstance(data, list):
        items = data
    else:
        return None
    if not isinstance(items, list):
        return None

    parsed: dict[int, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        qid = _int_value(item.get("id"))
        if qid is None:
            continue
        answer = (_coerce_text(item.get("answer")) or "").strip()
        # Distracteurs uniques, non vides, distincts de la réponse.
        distractors: list[str] = []
        seen = {answer.lower()} if answer else set()
        for cand in _coerce_str_list(item.get("distractors", item.get("wrong_answers"))):
            cand = cand.strip()
            key = cand.lower()
            if cand and key not in seen:
                seen.add(key)
                distractors.append(cand)
        if len(distractors) < 3:
            continue
        parsed[qid] = {"answer": answer, "distractors": distractors[:3]}

    return parsed or None


def parse_flashcard(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    front = _coerce_text(data.get("front", data.get("recto")))
    back = _coerce_text(data.get("back", data.get("verso")))
    if not _non_empty_str(front) or not _non_empty_str(back):
        return None
    tags = _coerce_str_list(data.get("tags", []))
    difficulty = _int_value(data.get("difficulty", 2))
    if difficulty not in (1, 2, 3):
        return None
    return {
        "front": front.strip(),
        "back": back.strip(),
        "tags": normalize_flashcard_tags(tags),
        "difficulty": difficulty,
    }


def parse_intensive_questions(raw: str | dict) -> dict | None:
    """Les questions d'une page en Intensif : `{rang d'unité: question}`.

    Sortie du modèle : chaque question est validée comme les autres — un QCM
    dont la bonne réponse n'est aucun choix est écarté, son explication et sa
    carte bornées (`_qcm_correction`) ; au plus une question ouverte par page,
    les suivantes sont écartées ; une unité sans question exploitable recevra
    la question de secours. None si rien d'exploitable."""
    data = _load_json(raw)
    if isinstance(data, dict):
        data = data.get("questions")
    if not isinstance(data, list):
        return None
    questions: dict[int, dict] = {}
    open_count = 0
    for item in data:
        if not isinstance(item, dict):
            continue
        unit = _int_value(item.get("unit", item.get("rank")))
        if unit is None or not 1 <= unit <= INTENSIVE_UNITS_PER_PAGE_MAX or unit in questions:
            continue
        qtype = "qcm" if str(item.get("question_type") or "").strip().lower() == "qcm" else "open"
        question = _coerce_text(item.get("question"))
        expected = _coerce_text(item.get("expected_answer"))
        limit = settings.INTENSIVE_QUESTION_MAX_CHARS
        if not _non_empty_str(question) or not _non_empty_str(expected):
            continue
        if len(question) > limit or len(expected) > limit:
            continue
        choices = [c.strip() for c in _coerce_str_list(item.get("choices", [])) if c.strip()][:4]
        if any(len(c) > settings.INTENSIVE_CHOICE_MAX_CHARS for c in choices):
            continue
        entry: dict = {
            "question_type": qtype,
            "question": repair_common_inline_math_artifacts(question.strip()),
            "choices": [repair_common_inline_math_artifacts(c) for c in choices],
            "expected_answer": repair_common_inline_math_artifacts(expected.strip()),
        }
        if qtype == "qcm":
            if len(entry["choices"]) < 3 or not resolve_expected_choice(entry["expected_answer"], entry["choices"]):
                continue
            entry["explanation"], entry["flashcard"] = _qcm_correction(item)
        else:
            if open_count >= 1:
                continue
            open_count += 1
            entry.update(choices=[], explanation="", flashcard=None)
        questions[unit] = entry
    return questions or None


def parse_selection_flashcards(raw: str | dict) -> list[dict] | None:
    """Les cartes proposées sur une sélection (B8) : 1 à
    `SELECTION_CARD_MAX_CARDS`, chacune validée comme une carte (`parse_flashcard`).

    Sortie du modèle, qui a lu un passage du PDF : un côté plus long que
    `SELECTION_CARD_FIELD_MAX_CHARS` écarte la carte, une carte qui renvoie au
    document aussi (le sas la servirait sans lui), et deux cartes de même
    recto/verso n'en font qu'une. None si rien d'exploitable."""
    from utils.text import document_reference

    data = _load_json(raw)
    if isinstance(data, dict):
        data = data.get("cards", data.get("flashcards"))
    if not isinstance(data, list):
        return None
    cards: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in data:
        card = parse_flashcard(item) if isinstance(item, dict) else None
        if card is None:
            continue
        if max(len(card["front"]), len(card["back"])) > settings.SELECTION_CARD_FIELD_MAX_CHARS:
            continue
        if document_reference(card["front"]) or document_reference(card["back"]):
            continue
        card["front"] = repair_common_inline_math_artifacts(card["front"])
        card["back"] = repair_common_inline_math_artifacts(card["back"])
        key = (card["front"].casefold(), card["back"].casefold())
        if key in seen:
            continue
        seen.add(key)
        cards.append(card)
        if len(cards) >= settings.SELECTION_CARD_MAX_CARDS:
            break
    return cards or None


def parse_flashcard_check(raw: str | dict) -> dict | None:
    """Relecture d'une carte : {verdict: "ok"|"fix"|"remove", front, back, reason}.
    Un « fix » sans recto ou verso n'est pas une correction exploitable ; un
    « remove » sans raison ne dit pas à l'élève pourquoi supprimer sa carte."""
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    verdict = str(data.get("verdict") or "").strip().lower()
    if verdict not in ("ok", "fix", "remove"):
        return None
    front = _coerce_text(data.get("front")) or ""
    back = _coerce_text(data.get("back")) or ""
    reason = _coerce_text(data.get("reason")) or ""
    if verdict == "fix" and not (_non_empty_str(front) and _non_empty_str(back)):
        return None
    if verdict == "remove" and not _non_empty_str(reason):
        return None
    return {"verdict": verdict, "front": front.strip(), "back": back.strip(), "reason": reason.strip()}


HIGHLIGHT_PURPOSES = ("key", "explain", "reference")
_HIGHLIGHT_MIN_CHARS = 15  # citations plus courtes = trop ambiguës à localiser
_HIGHLIGHT_MAX_ITEMS = 3


def parse_highlights(data: dict) -> list[dict]:
    """Citations à surligner dans la page PDF (champ optionnel, défaut [])."""
    if not isinstance(data, dict):
        return []
    raw = data.get("highlights", data.get("highlighted_quotes", data.get("quotes")))
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    items: list[dict] = []
    for entry in raw:
        if isinstance(entry, str):
            entry = {"quote": entry}
        if not isinstance(entry, dict):
            continue
        quote = _coerce_text(entry.get("quote", entry.get("text", entry.get("citation"))))
        if not isinstance(quote, str) or len(quote.strip()) < _HIGHLIGHT_MIN_CHARS:
            continue
        purpose = str(entry.get("purpose") or "").strip().lower()
        if purpose not in HIGHLIGHT_PURPOSES:
            purpose = "explain"
        items.append({"quote": quote.strip(), "purpose": purpose})
        if len(items) >= _HIGHLIGHT_MAX_ITEMS:
            break
    return items


def _parse_curiosity_signals(raw: dict) -> dict[str, bool]:
    if not isinstance(raw, dict):
        raw = {}
    return {
        "asked_follow_up_question": _bool_value(raw, "asked_follow_up_question", "askedFollowUpQuestion"),
        "asked_for_clarification": _bool_value(raw, "asked_for_clarification", "askedForClarification"),
        "asked_for_example": _bool_value(raw, "asked_for_example", "askedForExample"),
        "explored_beyond_required_answer": _bool_value(raw, "explored_beyond_required_answer", "exploredBeyondRequiredAnswer"),
    }


def _parse_creativity_signals(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raw = {}
    depth = _signal_value(raw, "depth_of_reflection", "depthOfReflection")
    if not isinstance(depth, (int, float)):
        depth = 0.0
    return {
        "goes_beyond_prompt": _bool_value(raw, "goes_beyond_prompt", "goesBeyondPrompt"),
        "makes_connections": _bool_value(raw, "makes_connections", "makesConnections"),
        "uses_analogy": _bool_value(raw, "uses_analogy", "usesAnalogy"),
        "personal_reformulation": _bool_value(raw, "personal_reformulation", "personalReformulation"),
        "original_hypothesis": _bool_value(raw, "original_hypothesis", "originalHypothesis"),
        "depth_of_reflection": _clamp(float(depth), 0.0, 1.0),
    }


def _bool_value(raw: dict, *keys: str) -> bool:
    value = _signal_value(raw, *keys)
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "oui"}
    return bool(value)


def _signal_value(raw: dict, *keys: str):
    for key in keys:
        if key in raw:
            return raw[key]
    return 0.0


def _parse_paragraph_mask(value) -> dict | None:
    if value is None:
        return {"enabled": False}
    if not isinstance(value, dict):
        return None

    enabled = value.get("enabled", False)
    if isinstance(enabled, int) and not isinstance(enabled, bool):
        enabled = bool(enabled)
    elif isinstance(enabled, str):
        enabled = enabled.lower() in ("true", "1", "yes")
    elif not isinstance(enabled, bool):
        enabled = False  # fallback safe
    if not enabled:
        return {"enabled": False}

    start_char = value.get("start_char")
    end_char = value.get("end_char")
    if not isinstance(start_char, int) or not isinstance(end_char, int):
        return None
    if start_char < 0 or end_char <= start_char:
        return None

    placeholder = value.get("placeholder", t("qa.mask_placeholder"))
    if not _non_empty_str(placeholder):
        return None

    return {
        "enabled": True,
        "start_char": start_char,
        "end_char": end_char,
        "placeholder": placeholder.strip(),
    }


def _load_json(raw: str | dict) -> Any:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return None

    text = _strip_markdown_fence(raw.strip())
    for candidate in _json_candidates(text):
        for variant in _json_parse_variants(candidate):
            try:
                return json.loads(variant)
            except (json.JSONDecodeError, RecursionError):
                # RecursionError : ~1 000 crochets imbriqués suffisent, et une
                # sortie du modèle peut les recopier d'un PDF (B5).
                pass
            parsed = _load_python_literal(variant)
            if parsed is not None:
                return parsed
    logger.debug("JSON LLM invalide: %s", raw[:200])
    return None


def _strip_markdown_fence(text: str) -> str:
    fenced = re.findall(r"```(?:json|JSON)?\s*(.*?)```", text, flags=re.DOTALL)
    if fenced:
        return "\n".join(block.strip() for block in fenced if block.strip()).strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


def _extract_json_object(text: str) -> str | None:
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    return text[start:end + 1]


def _json_candidates(text: str) -> list[str]:
    candidates = [text]
    extracted = _extract_json_object(text)
    if extracted is not None and extracted != text:
        candidates.append(extracted)
    candidates.extend(_extract_balanced_json_values(text))
    return _dedupe_strings(candidates)


def _json_parse_variants(text: str) -> list[str]:
    # La lecture réparée passe d'abord : elle ne diffère du texte que là où un
    # échappement JSON valide était en fait du LaTeX (`\theta`, `\tsubseteq`).
    repaired = _escape_invalid_json_backslashes(text)
    roots = [repaired, text] if repaired != text else [text]

    variants: list[str] = []
    for root in roots:
        variants.append(root)
        no_trailing = _remove_trailing_json_commas(root)
        variants.append(no_trailing)
        normalized_literals = _normalize_json_literals_outside_strings(no_trailing)
        variants.append(normalized_literals)
        variants.append(_quote_unquoted_json_keys(normalized_literals))
        variants.append(_complete_truncated_json(no_trailing))
    return _dedupe_strings(variants)


def _load_python_literal(text: str) -> Any:
    variants = [
        text,
        _python_literals_outside_strings(text),
        _quote_unquoted_json_keys(_python_literals_outside_strings(text)),
    ]
    for variant in _dedupe_strings(variants):
        try:
            return ast.literal_eval(variant)
        except (SyntaxError, ValueError, TypeError, RecursionError, MemoryError):
            continue
    return None


def _extract_balanced_json_values(text: str) -> list[str]:
    """Les valeurs JSON équilibrées qui commencent à chaque `{` ou `[`.

    Chaque départ relit le texte jusqu'à l'équilibre : seuls les
    `LLM_JSON_MAX_STARTS` premiers départs sont essayés. Sans plafond, une
    sortie faite de `[` (recopiée d'un PDF) coûtait un parcours par caractère,
    quadratique (B5). La valeur utile commence en tête de la réponse."""
    values: list[str] = []
    starts = 0
    for start, char in enumerate(text):
        if char not in "{[":
            continue
        starts += 1
        if starts > settings.LLM_JSON_MAX_STARTS:
            break
        stack: list[str] = []
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            current = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif current == "\\":
                    escaped = True
                elif current == '"':
                    in_string = False
                continue
            if current == '"':
                in_string = True
            elif current == "{":
                stack.append("}")
            elif current == "[":
                stack.append("]")
            elif current in "}]":
                if not stack or stack[-1] != current:
                    break
                stack.pop()
                if not stack:
                    values.append(text[start:index + 1])
                    break
    return values


def _remove_trailing_json_commas(text: str) -> str:
    return re.sub(r",(\s*[}\]])", r"\1", text)


def _quote_unquoted_json_keys(text: str) -> str:
    return re.sub(
        r'([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:',
        lambda match: f'{match.group(1)}"{match.group(2)}":',
        text,
    )


def _complete_truncated_json(text: str) -> str:
    stack: list[str] = []
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            stack.append("}")
        elif char == "[":
            stack.append("]")
        elif char in "}]":
            if stack and stack[-1] == char:
                stack.pop()

    suffix = ""
    if in_string:
        if escaped:
            suffix += "\\"
        suffix += '"'
    while stack:
        suffix += stack.pop()
    return text + suffix


def _normalize_json_literals_outside_strings(text: str) -> str:
    return _replace_literals_outside_strings(
        text,
        {"True": "true", "False": "false", "None": "null"},
    )


def _python_literals_outside_strings(text: str) -> str:
    return _replace_literals_outside_strings(
        text,
        {"true": "True", "false": "False", "null": "None"},
    )


def _replace_literals_outside_strings(text: str, replacements: dict[str, str]) -> str:
    result: list[str] = []
    in_string = False
    escaped = False
    index = 0
    keys = tuple(sorted(replacements, key=len, reverse=True))
    while index < len(text):
        char = text[index]
        if in_string:
            result.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            result.append(char)
            index += 1
            continue
        replaced = False
        for key in keys:
            if text.startswith(key, index) and _literal_boundary(text, index, len(key)):
                result.append(replacements[key])
                index += len(key)
                replaced = True
                break
        if not replaced:
            result.append(char)
            index += 1
    return "".join(result)


def _literal_boundary(text: str, start: int, length: int) -> bool:
    before = text[start - 1] if start > 0 else ""
    after = text[start + length] if start + length < len(text) else ""
    return not (before.isalnum() or before == "_") and not (after.isalnum() or after == "_")


def _dedupe_strings(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if not value or value in seen:
            continue
        result.append(value)
        seen.add(value)
    return result


_LETTERS_RE = re.compile(r"[A-Za-z]*")


def _escape_invalid_json_backslashes(text: str) -> str:
    r"""Repair common LLM JSON errors such as LaTeX ``\sim`` inside strings.

    Le décodage contraint d'Ollama n'admet après `\` qu'un échappement JSON
    valide : un modèle qui écrit le LaTeX avec un seul backslash est forcé de
    choisir `\t`, `\n`, `\b`, `\f` ou `\r` là où il voulait `\subseteq` ou `\in`,
    et produit `\tsubseteq`, `\tin` — du JSON valide, du LaTeX faux. Dans une
    formule (`$…$`, `\(…\)`, `\[…\]`), une lettre d'échappement suivie d'un nom
    de commande connu (`LATEX_COMMANDS`) est donc lue comme ce LaTeX, la
    lettre forcée en moins ; hors formule, seule une commande connue entière
    (`\theta`, `\nabla`) l'emporte sur le saut de ligne ou la tabulation."""
    valid_escapes = {'"', "\\", "/", "b", "f", "n", "r", "t", "u"}
    hex_digits = set(string.hexdigits)
    repaired: list[str] = []
    in_string = False
    in_math = False
    pending_backslash = False
    # Le caractère qui suit un `\\` (backslash littéral) : `\$` n'ouvre rien,
    # `\(` et `\[` ouvrent une formule.
    after_literal_backslash = False
    i = 0
    while i < len(text):
        char = text[i]

        if not in_string:
            repaired.append(char)
            if char == '"':
                in_string = True
                in_math = False
            i += 1
            continue

        if pending_backslash:
            word = _LETTERS_RE.match(text, i).group(0)  # sans recopier la fin du texte (B5)
            is_valid_unicode_escape = char == "u" and len(text[i + 1 : i + 5]) == 4 and all(
                item in hex_digits for item in text[i + 1 : i + 5]
            )
            pending_backslash = False
            if char in "bfnrt":
                if word in LATEX_COMMANDS or (in_math and len(word) > 1 and word[1:] not in LATEX_COMMANDS):
                    repaired.append("\\\\")
                    repaired.append(char)
                elif in_math and word[1:] in LATEX_COMMANDS:
                    repaired.append("\\\\")  # la lettre forcée tombe : `\tin` → `\in`
                else:
                    repaired.append("\\")
                    repaired.append(char)
            elif char == "\\":
                repaired.append("\\\\")
                after_literal_backslash = True
            elif char in valid_escapes and (char != "u" or is_valid_unicode_escape):
                repaired.append("\\")
                repaired.append(char)
            else:
                repaired.append("\\\\")
                repaired.append(char)
                if char in "([":
                    in_math = True
                elif char in ")]":
                    in_math = False
            i += 1
            continue

        if after_literal_backslash:
            after_literal_backslash = False
            if char in "([":
                in_math = True
            elif char in ")]":
                in_math = False
            if char in "$([)]":
                repaired.append(char)
                i += 1
                continue

        if char == "\\":
            pending_backslash = True
            i += 1
            continue

        if char == '"':
            in_string = False
            repaired.append(char)
            i += 1
            continue

        if char == "$":
            in_math = not in_math
            if text[i + 1 : i + 2] == "$":  # `$$` : un seul délimiteur
                repaired.append(char)
                i += 1
        if char == "\n":
            repaired.append("\\n")
        elif char == "\r":
            repaired.append("\\r")
        elif char == "\t":
            repaired.append("\\t")
        else:
            repaired.append(char)
        i += 1

    if pending_backslash:
        repaired.append("\\\\")
    return "".join(repaired)


def _normalize_verdict(value) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = re.sub(r"[\s_-]+", " ", value.strip().lower())
    aliases = {
        "correct": "correct",
        "correcte": "correct",
        "correct answer": "correct",
        "bonne réponse": "correct",
        "bonne reponse": "correct",
        "réponse correcte": "correct",
        "reponse correcte": "correct",
        "juste": "correct",
        "valid": "correct",
        "valide": "correct",
        "partial": "partial",
        "partiel": "partial",
        "partielle": "partial",
        "partiellement correct": "partial",
        "partiellement correcte": "partial",
        "partly correct": "partial",
        "incomplete": "partial",
        "incomplet": "partial",
        "incomplète": "partial",
        "incomplete answer": "partial",
        "à compléter": "partial",
        "a completer": "partial",
        "incorrect": "incorrect",
        "incorrecte": "incorrect",
        "réponse incorrecte": "incorrect",
        "reponse incorrecte": "incorrect",
        "faux": "incorrect",
        "fausse": "incorrect",
        "wrong": "incorrect",
        "hors sujet": "incorrect",
    }
    return aliases.get(normalized)


def _coerce_text(value) -> str | None:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return " ".join(item.strip() for item in value if item.strip())
    return None


def _coerce_str_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        result: list[str] = []
        for item in value:
            if isinstance(item, str):
                result.append(item)
            elif isinstance(item, (int, float, bool)):
                result.append(str(item))
            elif isinstance(item, dict):
                text = _coerce_text(
                    item.get("text", item.get("label", item.get("answer", item.get("value"))))
                )
                if text:
                    result.append(text)
        return result
    if isinstance(value, dict):
        return [
            str(item).strip()
            for _key, item in sorted(value.items())
            if isinstance(item, (str, int, float, bool)) and str(item).strip()
        ]
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        parts = re.split(r"\n+|(?:^|\s)[-•]\s+|;\s*", stripped)
        return [part.strip(" -•") for part in parts if part.strip(" -•")]
    if isinstance(value, (int, float, bool)):
        return [str(value)]
    return []


def _verdict_from_score(value) -> str | None:
    score = _number_value(value)
    if score is None:
        return None
    if score > 1.0:
        score = score / 100.0
    if score >= 0.75:
        return "correct"
    if score >= 0.30:
        return "partial"
    return "incorrect"


def _number_value(value) -> float | None:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip().replace(",", ".")
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    return None


def _int_value(value) -> int | None:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    number = _number_value(value)
    if number is None:
        return None
    return int(number)


def _non_empty_str(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def parse_document_digest(raw: str | dict) -> dict | None:
    """Fiche d'un document : {"subject", "summary", "keywords"}.

    Ne renvoie JAMAIS None : un import ne doit pas échouer parce que le modèle a
    bavardé. Chaque champ dégrade indépendamment — une matière valide avec un
    résumé vide reste utile pour le classement.
    """
    data = _load_json(raw)
    if not isinstance(data, dict):
        data = {}
    summary_raw = _coerce_text(
        data.get("summary", data.get("resume", data.get("résumé", "")))
    ) or ""
    keywords_raw = _coerce_str_list(
        data.get(
            "keywords",
            data.get("mots_cles", data.get("mots-clés", data.get("tags", []))),
        )
    )
    # La matière : une clé du vocabulaire (config/subjects.py) ; alias et noms de
    # langue (« maths », « English ») y sont ramenés.
    raw_subject = data.get("subject", data.get("matiere", data.get("matière", "")))
    subject = canonical_subject(raw_subject)
    if subject is None and is_generic_language(raw_subject):
        # « langues » n'est plus une matière : la langue est souvent nommée dans
        # le résumé ou les mots-clés que le modèle vient d'écrire.
        subject = detect_language(" ".join([summary_raw, *keywords_raw]))
    subject = subject or FALLBACK_SUBJECT
    return {
        "subject": subject,
        "summary": _clean_document_summary(summary_raw),
        "keywords": normalize_document_keywords(keywords_raw),
    }


# Ouverture creuse que le modèle produit malgré la consigne du prompt (essayée en
# formulation négative PUIS avec un exemple positif : gemma la remet quand même).
# Elle mange une douzaine de caractères sur les 220 affichables et n'apprend rien
# au lecteur, qui sait déjà qu'il regarde un document.
_SUMMARY_FILLER_OPENING = re.compile(
    r"^(?:ce document|ce cours|this document)\s+"
    r"(?:explique|présente|presente|traite\s+de|traite|aborde|décrit|decrit|couvre|"
    r"porte\s+sur|expose|explains|presents|covers|describes|discusses|introduces)\s+",
    flags=re.I,
)


def _clean_document_summary(text: str) -> str:
    """Une phrase propre : ni Markdown, ni préfixe « Résumé : », ni guillemet
    orphelin, tronquée sur un mot à DOCUMENT_SUMMARY_MAX_CHARS."""
    clean = " ".join(str(text or "").split())
    clean = re.sub(r"^[*_`#>\s]+|[*_`\s]+$", "", clean)
    clean = re.sub(r"^(résumé|resume|summary)\s*[:\-–]\s*", "", clean, flags=re.I)
    clean = clean.strip(' "“”')
    stripped = _SUMMARY_FILLER_OPENING.sub("", clean)
    # On ne garde le retrait que s'il laisse une phrase, pas un moignon.
    if len(stripped) >= 20:
        clean = stripped[0].upper() + stripped[1:]
    if len(clean) <= DOCUMENT_SUMMARY_MAX_CHARS:
        return clean
    cut = clean[:DOCUMENT_SUMMARY_MAX_CHARS]
    space = cut.rfind(" ")
    return (cut[:space] if space > 40 else cut).rstrip(" ,;:") + "…"


def parse_brainstorm_search_decision(raw: str | dict) -> dict | None:
    """Décision de recherche du brainstorming :
    {"search": bool, "queries": [str], "languages": bool}.

    ``languages`` (consulter le module Langues) ne dépend pas des requêtes : le
    portrait des langues se lit sans mots-clés.

    Tolérant : en cas d'échec, on renvoie un repli « pas de recherche » plutôt que
    None, pour que la conversation continue sans bloquer.
    """
    data = _load_json(raw)
    if not isinstance(data, dict):
        return {"search": False, "queries": [], "languages": False}
    # Strict : un « "false" » en chaîne ne doit pas valoir oui.
    languages = str(data.get("languages")).lower() == "true"
    search = bool(data.get("search"))
    queries_raw = data.get("queries") or []
    if isinstance(queries_raw, str):
        queries_raw = [queries_raw]
    queries = []
    for q in queries_raw if isinstance(queries_raw, list) else []:
        text = str(q or "").strip()
        if text:
            queries.append(text[:120])
    queries = queries[:3]
    if not queries:
        search = False
    return {"search": search, "queries": queries, "languages": languages}


# ── Parsers module langue ──────────────────────────────────────────────────────

def parse_lang_lesson(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    dialogue_raw = data.get("dialogue")
    if not isinstance(dialogue_raw, list) or len(dialogue_raw) < 3:
        return None
    dialogue = []
    for line in dialogue_raw:
        if not isinstance(line, dict):
            continue
        target = _coerce_text(line.get("target", ""))
        if not _non_empty_str(target):
            continue
        dialogue.append({
            "speaker": str(line.get("speaker", "A")),
            "target": (target or "").strip(),
            "phonetic": (_coerce_text(line.get("phonetic", "")) or "").strip(),
            "translation": (_coerce_text(line.get("translation", "")) or "").strip(),
        })
    if len(dialogue) < 3:
        return None
    notes_raw = data.get("notes") or {}
    notes = {
        "grammar": (_coerce_text(notes_raw.get("grammar", "")) or "").strip(),
        "pronunciation": (_coerce_text(notes_raw.get("pronunciation", "")) or "").strip(),
        "cultural": (_coerce_text(notes_raw.get("cultural", "")) or "").strip(),
    }
    vocabulary = []
    for v in (data.get("vocabulary") or []):
        if not isinstance(v, dict):
            continue
        word = _coerce_text(v.get("word", ""))
        if _non_empty_str(word):
            vocabulary.append({
                "word": (word or "").strip(),
                # Prononciation : suit le mot jusqu'au verso de sa flashcard.
                "phonetic": (_coerce_text(v.get("phonetic", "")) or "").strip(),
                "translation": (_coerce_text(v.get("translation", "")) or "").strip(),
                "example": (_coerce_text(v.get("example", "")) or "").strip(),
            })
    return {"dialogue": dialogue, "notes": notes, "vocabulary": vocabulary}


def parse_lang_correction(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    verdict = str(data.get("verdict", "incorrect")).lower().strip()
    if verdict not in {"correct", "partial", "incorrect"}:
        verdict = "incorrect"
    corrections = []
    for c in (data.get("corrections") or []):
        if not isinstance(c, dict):
            continue
        original = _coerce_text(c.get("original", ""))
        if _non_empty_str(original):
            corrections.append({
                "original": (original or "").strip(),
                "corrected": (_coerce_text(c.get("corrected", "")) or "").strip(),
                "error_type": (_coerce_text(c.get("error_type", "")) or "").strip(),
                "reason": (_coerce_text(c.get("reason", "")) or "").strip(),
            })
    score_raw = _number_value(data.get("score", 0.5))
    score = _clamp(float(score_raw or 0.5), 0.0, 1.0)
    return {
        "verdict": verdict,
        "corrections": corrections,
        "feedback": (_coerce_text(data.get("feedback", "")) or "").strip(),
        "score": score,
    }


def parse_lang_revision_quiz(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    exercises = []
    for ex in (data.get("exercises") or []):
        if not isinstance(ex, dict):
            continue
        prompt_fr = _coerce_text(ex.get("prompt_fr", ""))
        expected = _coerce_text(ex.get("expected", ""))
        if _non_empty_str(prompt_fr) and _non_empty_str(expected):
            item = {
                "type": "translation",
                "prompt_fr": (prompt_fr or "").strip(),
                "expected": (expected or "").strip(),
                "target_word": (_coerce_text(ex.get("target_word", "")) or "").strip(),
                "hint": (_coerce_text(ex.get("hint", "")) or "").strip(),
            }
            # card_id : présent uniquement quand l'item vient d'une carte SR (repli
            # déterministe) — permet le bouclage exact d'échéance sans LLM.
            card_id = _int_value(ex.get("card_id"))
            if card_id is not None:
                item["card_id"] = card_id
            exercises.append(item)
    return {"exercises": exercises} if exercises else None


# ── Séquenceur adaptatif : choix de type + contenu par render_kind ────────────

def _parse_qcm_list(items) -> list[dict]:
    out = []
    for ex in (items or []):
        if not isinstance(ex, dict):
            continue
        question = _coerce_text(ex.get("question", ""))
        choices = _coerce_str_list(ex.get("choices", []))
        if not _non_empty_str(question) or len(choices) < 2:
            continue
        correct = str(ex.get("correct", "A")).strip().upper()
        if correct not in {"A", "B", "C", "D"}:
            correct = "A"
        depth = str(ex.get("depth", "")).strip().lower()
        out.append({
            "question": (question or "").strip(),
            "choices": choices[:4],
            "correct": correct,
            "explanation": (_coerce_text(ex.get("explanation", "")) or "").strip(),
            "depth": "inference" if depth == "inference" else "literal",
        })
    return out


def parse_session_dialogue(raw: str | dict) -> dict | None:
    """render_kind=dialogue : réutilise la forme de parse_lang_lesson + thème."""
    base = parse_lang_lesson(raw)
    if not base:
        return None
    data = _load_json(raw)
    theme = _coerce_text(data.get("theme", "")) if isinstance(data, dict) else ""
    return {"kind": "dialogue", "theme": (theme or "").strip(), **base}


def parse_session_reading(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    text_target = _coerce_text(data.get("text_target", ""))
    if not _non_empty_str(text_target):
        return None
    glossary = []
    for g in (data.get("glossary") or []):
        if not isinstance(g, dict):
            continue
        word = _coerce_text(g.get("word", ""))
        if _non_empty_str(word):
            glossary.append({
                "word": (word or "").strip(),
                "phonetic": (_coerce_text(g.get("phonetic", "")) or "").strip(),
                "translation": (_coerce_text(g.get("translation", "")) or "").strip(),
            })
    return {
        "kind": "reading",
        "title": (_coerce_text(data.get("title", "")) or "").strip(),
        "text_target": (text_target or "").strip(),
        "text_translation": (_coerce_text(data.get("text_translation", "")) or "").strip(),
        "glossary": glossary,
        "questions": _parse_qcm_list(data.get("questions")),
    }


def parse_session_vocabulary(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    items = []
    for it in (data.get("items") or []):
        if not isinstance(it, dict):
            continue
        word = _coerce_text(it.get("word", ""))
        if not _non_empty_str(word):
            continue
        items.append({
            "word": (word or "").strip(),
            "translation": (_coerce_text(it.get("translation", "")) or "").strip(),
            # Translittération/ton optionnels (scripts non-latins / langues tonales).
            "phonetic": (_coerce_text(it.get("phonetic", "")) or "").strip(),
            "tone": (_coerce_text(it.get("tone", "")) or "").strip(),
            "example_target": (_coerce_text(it.get("example_target", "")) or "").strip(),
            "example_translation": (_coerce_text(it.get("example_translation", "")) or "").strip(),
        })
    if not items:
        return None
    return {"kind": "vocabulary", "items": items, "questions": _parse_qcm_list(data.get("questions"))}


def parse_session_phonetics(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    focus = _coerce_text(data.get("focus_sound", ""))
    if not _non_empty_str(focus):
        return None
    pairs = []
    for p in (data.get("minimal_pairs") or []):
        if not isinstance(p, dict):
            continue
        a = _coerce_text(p.get("a", ""))
        b = _coerce_text(p.get("b", ""))
        if _non_empty_str(a) and _non_empty_str(b):
            pairs.append({
                "a": (a or "").strip(),
                "b": (b or "").strip(),
                "note": (_coerce_text(p.get("note", "")) or "").strip(),
            })
    drills = []
    for d in (data.get("drills") or []):
        if not isinstance(d, dict):
            continue
        kind = str(d.get("kind", "")).strip().lower()
        translation = (_coerce_text(d.get("translation", "")) or "").strip()
        if kind == "stress":
            # Placer l'accent tonique : correction côté client (index attendu connu).
            word = _coerce_text(d.get("word", ""))
            syllables = _coerce_str_list(d.get("syllables", []))
            idx = _int_value(d.get("stressed_index"))
            if _non_empty_str(word) and len(syllables) >= 2 and idx is not None and 0 <= idx < len(syllables):
                drills.append({
                    "kind": "stress", "word": (word or "").strip(),
                    "syllables": syllables, "stressed_index": idx, "translation": translation,
                })
        elif kind == "spell_to_sound":
            # Associer graphie ↔ transcription : QCM corrigé côté client.
            written = _coerce_text(d.get("written", ""))
            options = _coerce_str_list(d.get("options", []))
            ans = _int_value(d.get("answer"))
            if _non_empty_str(written) and len(options) >= 2 and ans is not None and 0 <= ans < len(options):
                drills.append({
                    "kind": "spell_to_sound", "written": (written or "").strip(),
                    "options": options[:4], "answer": ans, "translation": translation,
                })
        else:
            target = _coerce_text(d.get("target", ""))
            if _non_empty_str(target):
                drills.append({
                    "kind": "read",
                    "target": (target or "").strip(),
                    "phonetic": (_coerce_text(d.get("phonetic", "")) or "").strip(),
                    # Ton optionnel (langues tonales) ; vide sinon.
                    "tone": (_coerce_text(d.get("tone", "")) or "").strip(),
                    "translation": translation,
                })
    if not pairs and not drills:
        return None
    return {
        "kind": "phonetics",
        "focus_sound": (focus or "").strip(),
        "explanation": (_coerce_text(data.get("explanation", "")) or "").strip(),
        "minimal_pairs": pairs,
        "drills": drills,
    }


def parse_session_translation(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    items = []
    for it in (data.get("items") or []):
        if not isinstance(it, dict):
            continue
        prompt_fr = _coerce_text(it.get("prompt_fr", ""))
        expected = _coerce_text(it.get("expected", ""))
        if _non_empty_str(prompt_fr) and _non_empty_str(expected):
            items.append({
                "prompt_fr": (prompt_fr or "").strip(),
                "expected": (expected or "").strip(),
                "hint": (_coerce_text(it.get("hint", "")) or "").strip(),
            })
    if not items:
        return None
    return {"kind": "translation", "items": items}


def parse_session_dictation(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    segments = []
    for s in (data.get("segments") or []):
        if not isinstance(s, dict):
            continue
        target = _coerce_text(s.get("target", ""))
        if _non_empty_str(target):
            segments.append({
                "target": (target or "").strip(),
                "phonetic": (_coerce_text(s.get("phonetic", "")) or "").strip(),
                "translation": (_coerce_text(s.get("translation", "")) or "").strip(),
            })
    if not segments:
        return None
    return {"kind": "dictation", "segments": segments}


def _parse_production_step(obj, ref_key: str) -> dict | None:
    """Un palier de production (guided/free) : {prompt, <ref_key>, hint}."""
    if not isinstance(obj, dict):
        return None
    prompt = _coerce_text(obj.get("prompt", ""))
    if not _non_empty_str(prompt):
        return None
    return {
        "prompt": (prompt or "").strip(),
        ref_key: (_coerce_text(obj.get(ref_key, "")) or "").strip(),
        "hint": (_coerce_text(obj.get("hint", "")) or "").strip(),
    }


def parse_session_production(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    instructions = (_coerce_text(data.get("instructions", "")) or "").strip()

    # Forme « 2 paliers » (guidé → libre) : échafaudage avant production réelle.
    if "guided" in data or "free" in data:
        guided = _parse_production_step(data.get("guided"), "expected")
        free = _parse_production_step(data.get("free"), "reference")
        if free:  # le palier libre est le cœur ; le guidé est optionnel
            return {
                "kind": "production", "mode": "two_step",
                "instructions": instructions, "guided": guided, "free": free,
            }

    # Forme historique : liste de tâches one-shot.
    tasks = []
    for tk in (data.get("tasks") or []):
        if not isinstance(tk, dict):
            continue
        prompt = _coerce_text(tk.get("prompt", ""))
        if not _non_empty_str(prompt):
            continue
        tasks.append({
            "prompt": (prompt or "").strip(),
            "context": (_coerce_text(tk.get("context", "")) or "").strip(),
            "reference": (_coerce_text(tk.get("reference", "")) or "").strip(),
            "hint": (_coerce_text(tk.get("hint", "")) or "").strip(),
        })
    if not tasks:
        return None
    return {"kind": "production", "mode": "tasks", "instructions": instructions, "tasks": tasks}


def parse_session_revision(raw: str | dict) -> dict | None:
    """render_kind=revision : réutilise le quiz de révision existant."""
    base = parse_lang_revision_quiz(raw)
    if not base:
        return None
    return {"kind": "revision", **base}


def parse_session_writing(raw: str | dict) -> dict | None:
    """render_kind=writing : intégration de l'écriture (signes + lecture + drill)."""
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    signs = []
    for s in (data.get("signs") or []):
        if not isinstance(s, dict):
            continue
        sign = _coerce_text(s.get("sign", ""))
        if not _non_empty_str(sign):
            continue
        signs.append({
            "sign": (sign or "").strip(),
            "name": (_coerce_text(s.get("name", "")) or "").strip(),
            "sound": (_coerce_text(s.get("sound", "")) or "").strip(),
            "translit": (_coerce_text(s.get("translit", "")) or "").strip(),
            # Ton optionnel (langues tonales : mandarin, thaï…) ; vide sinon.
            "tone": (_coerce_text(s.get("tone", "")) or "").strip(),
            "example_word": (_coerce_text(s.get("example_word", "")) or "").strip(),
            "example_translit": (_coerce_text(s.get("example_translit", "")) or "").strip(),
            "example_translation": (_coerce_text(s.get("example_translation", "")) or "").strip(),
        })
    reading = []
    for r in (data.get("reading") or []):
        if not isinstance(r, dict):
            continue
        target = _coerce_text(r.get("target", ""))
        if _non_empty_str(target):
            reading.append({
                "target": (target or "").strip(),
                "translit": (_coerce_text(r.get("translit", "")) or "").strip(),
                "translation": (_coerce_text(r.get("translation", "")) or "").strip(),
            })
    if not signs and not reading:
        return None
    return {
        "kind": "writing",
        "intro": (_coerce_text(data.get("intro", "")) or "").strip(),
        "signs": signs,
        "reading": reading,
        "drill": _parse_qcm_list(data.get("drill")),
    }


def parse_lesson_plan(raw: str | dict) -> dict | None:
    """Plan de séance : {theme, intro} (le reste de l'arc est construit côté code)."""
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    theme = _coerce_text(data.get("theme", ""))
    if not _non_empty_str(theme):
        return None
    return {
        "theme": (theme or "").strip(),
        "intro": (_coerce_text(data.get("intro", "")) or "").strip(),
    }


def parse_placement_test(raw: str | dict) -> dict | None:
    """Test de niveau : liste d'items (qcm/translation) de difficulté croissante."""
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    items = []
    for i, it in enumerate(data.get("items") or []):
        if not isinstance(it, dict):
            continue
        question = _coerce_text(it.get("question", ""))
        if not _non_empty_str(question):
            continue
        fmt = str(it.get("format", "qcm")).strip().lower()
        fmt = "translation" if fmt == "translation" else "qcm"
        level = str(it.get("level", "A1")).strip().upper()
        if level not in {"A1", "A2", "B1", "B2", "C1", "C2"}:
            level = "A1"
        item = {
            "id": it.get("id", i + 1),
            "level": level,
            "skill": (_coerce_text(it.get("skill", "")) or "comprehension").strip(),
            "format": fmt,
            "question": (question or "").strip(),
        }
        if fmt == "qcm":
            choices = _coerce_str_list(it.get("choices", []))
            if len(choices) < 2:
                continue
            correct = str(it.get("correct", "A")).strip().upper()
            item["choices"] = choices[:4]
            item["correct"] = correct if correct in {"A", "B", "C", "D"} else "A"
        else:
            item["expected"] = (_coerce_text(it.get("expected", "")) or "").strip()
        items.append(item)
    return {"items": items} if items else None


def parse_placement_eval(raw: str | dict) -> dict | None:
    """Estimation CEFR à partir des réponses : {cefr, can_read_script, comment}."""
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    cefr = str(data.get("cefr", "A1")).strip().upper()
    if cefr not in {"A1", "A2", "B1", "B2", "C1", "C2"}:
        cefr = "A1"
    return {
        "cefr": cefr,
        "can_read_script": bool(data.get("can_read_script", False)),
        "comment": (_coerce_text(data.get("comment", "")) or "").strip(),
    }


# ── Types interactifs (correction côté client) : validation STRICTE ────────────
#
# Un exercice dont la correction automatique est fausse est PIRE que pas
# d'exercice. Les parseurs rejettent donc tout item dont la solution est
# incohérente (blank absent de la phrase, tokens != solution, answer hors borne).

def _fold_token(s: str) -> str:
    """Comparaison de tokens insensible à la casse/accents/espaces (validation ordering)."""
    import unicodedata
    norm = unicodedata.normalize("NFD", (s or "").strip().lower())
    return "".join(c for c in norm if unicodedata.category(c) != "Mn")


def parse_session_cloze(raw: str | dict) -> dict | None:
    """render_kind=cloze : complétion à trous, mode 'bank' (banque) ou 'free' (saisie)."""
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    mode = str(data.get("mode", "")).strip().lower()
    mode = "bank" if mode == "bank" else "free"
    sentences = []
    for s in (data.get("sentences") or []):
        if not isinstance(s, dict):
            continue
        text = _coerce_text(s.get("text", ""))
        blanks = _coerce_str_list(s.get("blanks", []))
        if not _non_empty_str(text) or not blanks:
            continue
        n_holes = text.count("___")
        if n_holes != len(blanks):  # cohérence trous ↔ réponses
            continue
        item = {
            "text": (text or "").strip(),
            "blanks": [b.strip() for b in blanks],
            "translation": (_coerce_text(s.get("translation", "")) or "").strip(),
        }
        if mode == "bank":
            options = _coerce_str_list(s.get("options", []))
            folded = {_fold_token(o) for o in options}
            # Chaque réponse DOIT figurer dans la banque, sinon non corrigeable.
            if not options or any(_fold_token(b) not in folded for b in item["blanks"]):
                continue
            item["options"] = [o.strip() for o in options]
        sentences.append(item)
    if not sentences:
        return None
    return {"kind": "cloze", "mode": mode,
            "instructions": (_coerce_text(data.get("instructions", "")) or "").strip(),
            "sentences": sentences}


def parse_session_ordering(raw: str | dict) -> dict | None:
    """render_kind=ordering : remise en ordre / construction depuis fragments."""
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    items = []
    for it in (data.get("items") or []):
        if not isinstance(it, dict):
            continue
        tokens = _coerce_str_list(it.get("tokens", []))
        solution = _coerce_str_list(it.get("solution", []))
        if len(tokens) < 2 or len(solution) < 2:
            continue
        # tokens DOIT être un réarrangement exact de solution (même multiset).
        if sorted(_fold_token(t) for t in tokens) != sorted(_fold_token(t) for t in solution):
            continue
        items.append({
            "tokens": [t.strip() for t in tokens],
            "solution": [t.strip() for t in solution],
            "translation": (_coerce_text(it.get("translation", "")) or "").strip(),
        })
    if not items:
        return None
    return {"kind": "ordering",
            "task": (_coerce_text(data.get("task", "")) or "").strip(),
            "items": items}


def parse_session_matching(raw: str | dict) -> dict | None:
    """render_kind=matching : appariement (relier paires)."""
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    pairs = []
    seen_left: set[str] = set()
    for p in (data.get("pairs") or []):
        if not isinstance(p, dict):
            continue
        left = _coerce_text(p.get("left", ""))
        right = _coerce_text(p.get("right", ""))
        if not _non_empty_str(left) or not _non_empty_str(right):
            continue
        key = _fold_token(left)
        if key in seen_left:  # pas de gauche en double (appariement ambigu)
            continue
        seen_left.add(key)
        pairs.append({"left": (left or "").strip(), "right": (right or "").strip()})
    if len(pairs) < 2:
        return None
    return {"kind": "matching",
            "task": (_coerce_text(data.get("task", "")) or "").strip(),
            "pairs": pairs}


def parse_session_transform(raw: str | dict) -> dict | None:
    """render_kind=transform : conjugaison / transformation guidée."""
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    items = []
    for it in (data.get("items") or []):
        if not isinstance(it, dict):
            continue
        source = _coerce_text(it.get("source", ""))
        expected = _coerce_text(it.get("expected", ""))
        if not _non_empty_str(source) or not _non_empty_str(expected):
            continue
        items.append({
            "source": (source or "").strip(),
            "expected": (expected or "").strip(),
            "focus": (_coerce_text(it.get("focus", "")) or "").strip(),
            "hint": (_coerce_text(it.get("hint", "")) or "").strip(),
        })
    if not items:
        return None
    return {"kind": "transform",
            "task": (_coerce_text(data.get("task", "")) or "").strip(),
            "items": items}


# render_kind -> parser de contenu. Source de vérité du dispatch côté LLM.
LANG_CONTENT_PARSERS: dict = {
    "dialogue": parse_session_dialogue,
    "reading": parse_session_reading,
    "vocabulary": parse_session_vocabulary,
    "phonetics": parse_session_phonetics,
    "translation": parse_session_translation,
    "dictation": parse_session_dictation,
    "production": parse_session_production,
    "revision": parse_session_revision,
    "writing": parse_session_writing,
    "cloze": parse_session_cloze,
    "ordering": parse_session_ordering,
    "matching": parse_session_matching,
    "transform": parse_session_transform,
}


def _normalize_curiosity_tone(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    token = subject_token(value)
    aliases = {
        "calme": "calm",
        "calm": "calm",
        "intriguant": "intriguing",
        "intrigant": "intriguing",
        "intriguing": "intriguing",
        "concret": "concrete",
        "concrete": "concrete",
        "ludique": "playful",
        "playful": "playful",
    }
    return aliases.get(token)


# ── Module langue — méthode « feuilleton » (G3) ───────────────────────────────
# Parseurs STRUCTURELS : types, champs requis, formes normalisées. Ce qui
# dépend du contexte (bornes du palier, locuteurs de la bible, sous-chaînes du
# texte, lexique de l'apprenant) est vérifié ensuite par les validateurs
# déterministes de services/lang_episodes.py (G4-G10), qui disent POURQUOI une
# sortie est refusée — c'est cette raison que reçoit la tentative suivante.

_LANG_NOTE_KINDS = ("grammaire", "usage", "culture", "prononciation")
_LANG_POS = (
    "nom", "verbe", "adjectif", "adverbe", "pronom", "préposition", "conjonction",
    "déterminant", "interjection", "expression", "nom propre", "numéral", "particule",
)
_LANG_TONES = ("encourager", "feliciter", "rassurer")
# Un profil à la langue d'explication anglaise reçoit des prompts anglais : les
# valeurs d'énumération qu'il renvoie sont ramenées aux valeurs canoniques, que
# le code compare (`pos.startswith("nom")`, genre allemand, ton des messages).
_LANG_ENUM_SYNONYMS = {
    "noun": "nom", "common noun": "nom", "proper noun": "nom propre", "verb": "verbe",
    "adjective": "adjectif", "adverb": "adverbe", "pronoun": "pronom", "preposition": "préposition",
    "conjunction": "conjonction", "determiner": "déterminant", "article": "déterminant",
    "numeral": "numéral", "number": "numéral", "particle": "particule",
    "grammar": "grammaire", "pronunciation": "prononciation",
    "encourage": "encourager", "congratulate": "feliciter", "reassure": "rassurer",
}


def _lang_enum(value: str) -> str:
    return _LANG_ENUM_SYNONYMS.get(value, value)


def _str(value) -> str:
    text = _coerce_text(value)
    return (text or "").strip()


def parse_lang_story_bible(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    characters = []
    for c in data.get("characters") or []:
        if isinstance(c, dict) and _str(c.get("name")):
            characters.append({"name": _str(c.get("name")), "role": _str(c.get("role")), "trait": _str(c.get("trait"))})
    if len(characters) < 2:
        return None
    return {
        "characters": characters[:6],
        "setting": _str(data.get("setting")),
        "comic_springs": _str(data.get("comic_springs")),
        "register_notes": _str(data.get("register_notes")),
    }


def parse_lang_story_arc(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if isinstance(data, list):
        data = {"beats": data}
    if not isinstance(data, dict):
        return None
    beats = []
    for i, b in enumerate(data.get("beats") or [], start=1):
        if isinstance(b, dict) and _str(b.get("beat")):
            beats.append({"n": _int_value(b.get("n")) or i, "beat": _str(b.get("beat")), "hook": _str(b.get("hook"))})
    if not beats:
        return None
    beats.sort(key=lambda b: b["n"])
    return {"beats": beats}


def parse_lang_episode_text(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    lines = []
    for ln in data.get("lines") or data.get("dialogue") or []:
        if not isinstance(ln, dict):
            continue
        text = _str(ln.get("text", ln.get("target")))
        if not text:
            continue
        entry = {
            "speaker": _str(ln.get("speaker")),
            "text": text,
            "translation": _str(ln.get("translation")),
        }
        tokens = ln.get("tokens")
        if isinstance(tokens, list):
            entry["tokens"] = [t if isinstance(t, str) else str(t) for t in tokens]
        lines.append(entry)
    if not lines:
        return None
    return {
        "title": _str(data.get("title")),
        "lines": lines,
        "summary": _str(data.get("summary")),
        "teaser": _str(data.get("teaser")),
    }


# Les chaînes d'une entrée de glossaire, dans l'ordre où le prompt les demande
# (`prompts.build_lang_episode_glossary_prompt`) : le mot et sa traduction DANS
# le texte (la bulle), puis son LEMME, la prononciation de ce lemme — écrite par
# Clikoda pour les langues latines — et son sens hors du texte, un verbe à
# l'infinitif (la carte, la consigne d'écriture) ; enfin la nature et le genre.
GLOSSARY_FIELDS = ("form", "translation", "lemma", "lemma_translation", "pos", "gender")
GLOSSARY_FIELDS_PRON = ("form", "translation", "lemma", "pron", "lemma_translation", "pos", "gender")


def glossary_fields(pron: bool) -> tuple[str, ...]:
    return GLOSSARY_FIELDS_PRON if pron else GLOSSARY_FIELDS


def _glossary_entry(item, fields: tuple[str, ...]) -> dict | None:
    if isinstance(item, (list, tuple)):
        values = dict(zip(fields, (_str(x) for x in item)))
    elif isinstance(item, dict):
        values = {
            "form": _str(item.get("form", item.get("word"))), "lemma": _str(item.get("lemma")),
            "lemma_translation": _str(item.get("lemma_translation")), "translation": _str(item.get("translation")),
            "pos": _str(item.get("pos")), "gender": _str(item.get("gender")),
            "pron": _str(item.get("pron", item.get("pronunciation"))),
        }
    else:
        return None
    # Un mot-outil reçoit parfois son sens sans traduction dans le texte (« el » :
    # « », puis « le ») : la bulle prend alors le sens du lemme.
    form = values.get("form", "")
    translation = values.get("translation", "") or values.get("lemma_translation", "")
    if not form or not translation:
        return None
    pos = _lang_enum(values.get("pos", "").lower())
    # Entrée DÉCALÉE : Clikoda a sauté une chaîne, la nature tombe dans une
    # traduction et le genre (ou rien) dans la nature — « park's » traduit par
    # « nom ». Écartée, elle sera redemandée comme un mot manquant.
    if pos not in _LANG_POS and any(
        _lang_enum(values.get(key, "").lower()) in _LANG_POS for key in ("translation", "lemma_translation")
    ):
        return None
    gender = values.get("gender", "").lower()[:1]
    # Prononciation (langues latines) : les barres ou crochets de l'API sont
    # retirés, l'affichage pose les siens.
    pron = values.get("pron", "").strip("/[]").strip()
    return {
        "form": form, "lemma": values.get("lemma") or form, "translation": translation,
        "lemma_translation": values.get("lemma_translation") or None,
        "pos": pos if pos in _LANG_POS else (pos or "expression"),
        "gender": gender if gender in ("m", "f", "n") else None,
        "pron": pron or None,
    }


def lang_episode_glossary_schema(words: int, pron: bool) -> dict:
    """Schéma des sorties structurées d'Ollama pour le glossaire : EXACTEMENT
    une entrée par mot demandé (`glossary_fields` : six chaînes, sept avec la
    prononciation), au plus cinq expressions. Le décodage ne peut plus refermer
    la liste trop tôt ; le contenu reste jugé par `lang_episodes.check_glossary`."""
    width = len(glossary_fields(pron))
    entry = {"type": "array", "items": {"type": "string"}, "minItems": width, "maxItems": width}
    return {
        "type": "object",
        "properties": {
            "entries": {"type": "array", "items": entry, "minItems": int(words), "maxItems": int(words)},
            "expressions": {"type": "array", "items": entry, "maxItems": 5},
        },
        "required": ["entries", "expressions"],
    }


def parse_lang_episode_glossary(raw: str | dict, pron: bool = False) -> dict | None:
    """`pron` : le prompt a demandé la prononciation (langues latines), donc une
    chaîne de plus dans chaque entrée (`glossary_fields`)."""
    data = _load_json(raw)
    if isinstance(data, list):
        data = {"entries": data}
    if not isinstance(data, dict):
        return None
    fields = glossary_fields(pron)
    entries = [e for e in (_glossary_entry(it, fields) for it in data.get("entries") or data.get("glossary") or []) if e]
    expressions = [e for e in (_glossary_entry(it, fields) for it in data.get("expressions") or []) if e]
    for e in expressions:
        e["pos"] = "expression"
    return {"entries": entries, "expressions": expressions} if entries or expressions else None


# Carte manuelle : les champs dans l'ordre où le modèle les écrit — le mot tel
# qu'écrit sur la carte d'abord, SA langue ensuite (décidée avant le mot, elle
# se trompait plus souvent au banc du 2026-10-19), puis la prononciation collée
# au lemme, comme dans le glossaire du feuilleton.
MANUAL_CARD_LANG_FIELDS = ("form", "language", "lemma", "pron", "meaning", "pos", "gender")
MANUAL_CARD_NO_LANGUAGE = "none"
# Lettres attendues dans le lemme, par écriture de LANGUAGE_SCRIPTS (début du
# nom Unicode). Contraint à la liste fermée, le modèle y range parfois un mot
# d'une langue absente de la liste — un mot français classé en hindi.
_SCRIPT_LETTERS: dict[str, tuple[str, ...]] = {
    "latin": ("LATIN",), "cyrillic": ("CYRILLIC",), "greek": ("GREEK",), "hangul": ("HANGUL",),
    "hanzi": ("CJK",), "japanese": ("HIRAGANA", "KATAKANA", "CJK"), "arabic": ("ARABIC",),
    "hebrew": ("HEBREW",), "devanagari": ("DEVANAGARI",), "thai": ("THAI",),
}


def _written_in(text: str, script: str) -> bool:
    prefixes = _SCRIPT_LETTERS.get(script)
    if not prefixes:
        return True
    return any(unicodedata.name(c, "").startswith(prefixes) for c in text if c.isalpha())


def manual_card_lang_schema(languages) -> dict:
    """Sortie structurée des règles de langue d'une carte manuelle : la langue
    est imposée au décodage parmi les codes connus, ou « none »."""
    properties: dict = {key: {"type": "string"} for key in MANUAL_CARD_LANG_FIELDS}
    properties["language"] = {"type": "string", "enum": [*languages, MANUAL_CARD_NO_LANGUAGE]}
    return {"type": "object", "properties": properties, "required": list(MANUAL_CARD_LANG_FIELDS)}


def parse_manual_card_lang(raw: str | dict) -> dict | None:
    """{language, form, lemma, pron, meaning, pos, gender} ; `language` vaut None quand
    la carte n'est pas du vocabulaire (ou que la langue n'est pas un code connu),
    et rien d'autre n'est alors rendu. None si la sortie n'est pas un objet."""
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    language = _str(data.get("language")).lower()
    lemma = _str(data.get("lemma"))
    if language not in LANGUAGE_SCRIPTS or (lemma and not _written_in(lemma, LANGUAGE_SCRIPTS[language])):
        return {"language": None}
    pos = _lang_enum(_str(data.get("pos")).lower())
    gender = _str(data.get("gender")).lower()[:1]
    return {
        "language": language,
        "form": _str(data.get("form")),
        "lemma": lemma,
        # Barres et crochets de l'API retirés : l'affichage pose les siens.
        "pron": _str(data.get("pron")).strip("/[]").strip() or None,
        "meaning": _str(data.get("meaning")),
        "pos": pos if pos in _LANG_POS else None,
        "gender": gender if gender in ("m", "f", "n") else None,
    }


def parse_lang_episode_notes_point(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    notes = []
    for n in data.get("notes") or []:
        if not isinstance(n, dict):
            continue
        line = _int_value(n.get("line"))
        text, anchor = _str(n.get("text")), _str(n.get("anchor"))
        if line is None or not text or not anchor:
            continue
        kind = _lang_enum(_str(n.get("kind")).lower())
        notes.append({"line": line, "anchor": anchor, "kind": kind if kind in _LANG_NOTE_KINDS else "usage", "text": text})
    point = data.get("point")
    if not isinstance(point, dict):
        return None
    examples = [e for e in (_str(x) for x in point.get("examples") or []) if e]
    variants = []
    for v in point.get("variants") or []:
        if isinstance(v, dict) and _str(v.get("example")):
            distractors = [d for d in (_str(x) for x in v.get("distractors") or []) if d]
            variants.append({"example": _str(v.get("example")), "distractors": distractors})
    parsed_point = {
        "observation": _str(point.get("observation")),
        "explanation": _str(point.get("explanation")),
        "examples": examples,
        "variants": variants,
    }
    if not parsed_point["explanation"] or not examples:
        return None
    return {"notes": notes, "point": parsed_point}


def parse_lang_weekly_analysis(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    observations = [o for o in _coerce_str_list(data.get("observations")) if o.strip()][:4]
    if not observations:
        return None
    tone = _lang_enum(_str(data.get("tone")).lower())
    return {
        "observations": [o.strip() for o in observations],
        "tone": tone if tone in _LANG_TONES else "encourager",
        "suggestion": _str(data.get("suggestion")),
    }


# ── Leçon d'un point (services/lang_point_lesson.py) ──────────────────────────
# Structure seulement : les bornes, l'écriture cible et la langue d'explication
# sont vérifiées ensuite par `lang_point_lesson.validate_lesson`, qui dit
# POURQUOI une leçon est refusée.

def _lesson_forms(value) -> dict | None:
    """Tableau de formes : {"columns": [...], "rows": [[...]]}, ou une liste de
    lignes dont la première est l'en-tête. Lignes complétées à la largeur de
    l'en-tête ; un tableau vide vaut None (il est facultatif)."""
    if isinstance(value, list) and value and all(isinstance(r, (list, tuple)) for r in value):
        value = {"columns": value[0], "rows": value[1:]}
    if not isinstance(value, dict):
        return None
    columns = [_str(c) for c in value.get("columns") or value.get("headers") or [] if not isinstance(c, (list, dict))]
    rows = []
    for row in value.get("rows") or []:
        if isinstance(row, (list, tuple)):
            cells = [_str(c) for c in row]
            if any(cells):
                rows.append(cells)
    width = max([len(columns)] + [len(r) for r in rows]) if (columns or rows) else 0
    if not rows or width < 2:
        return None
    columns = (columns + [""] * width)[:width]
    return {"columns": columns, "rows": [(r + [""] * width)[:width] for r in rows]}


def parse_lang_point_lesson(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    rule = _str(data.get("rule"))
    uses = []
    for u in data.get("uses") or []:
        if isinstance(u, dict) and _str(u.get("use")):
            uses.append({"use": _str(u.get("use")), "example": _str(u.get("example")),
                         "translation": _str(u.get("translation"))})
    pitfalls = []
    for p in data.get("pitfalls") or []:
        if isinstance(p, dict) and _str(p.get("wrong")) and _str(p.get("right")):
            pitfalls.append({"wrong": _str(p.get("wrong")), "right": _str(p.get("right")), "why": _str(p.get("why"))})
    examples = []
    for e in data.get("examples") or []:
        if isinstance(e, dict) and _str(e.get("text")):
            examples.append({"text": _str(e.get("text")), "translation": _str(e.get("translation"))})
    if not rule or not examples:
        return None
    return {"rule": rule, "forms": _lesson_forms(data.get("forms")), "uses": uses, "pitfalls": pitfalls,
            "examples": examples, "remember": _str(data.get("remember"))}


# ── Correction d'une expression écrite (services/lang_writing.py) ─────────────

_WRITING_VERDICTS = {
    "correct": "correct", "juste": "correct", "partial": "partial", "partiel": "partial",
    "partiellement correct": "partial", "partially correct": "partial", "incorrect": "incorrect",
    "faux": "incorrect", "wrong": "incorrect",
}
# Le vocabulaire des erreurs est celui de la correction héritée
# (config.settings.LANG_WRITING_ERROR_TYPES). Un prompt anglais les nomme en
# anglais (WRITING_ERROR_TYPES_EN) ; ses réponses sont ramenées ici aux valeurs
# canoniques, avec les variantes qu'un petit modèle écrit à leur place.
WRITING_ERROR_TYPES_EN = {
    "genre": "gender", "accord": "agreement", "conjugaison": "conjugation", "ordre des mots": "word order",
    "préposition": "preposition", "faux-ami": "false friend", "orthographe": "spelling",
    "registre": "register", "vocabulaire": "vocabulary",
}
_WRITING_ERROR_SYNONYMS = {en: fr for fr, en in WRITING_ERROR_TYPES_EN.items()} | {
    "verb form": "conjugaison", "tense": "conjugaison", "ordre": "ordre des mots", "faux ami": "faux-ami",
    "orthography": "orthographe", "accent": "orthographe", "accents": "orthographe",
    "word choice": "vocabulaire", "lexique": "vocabulaire",
}


def parse_lang_writing_feedback(raw: str | dict) -> dict | None:
    from config.settings import LANG_WRITING_ERROR_TYPES

    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    verdict = _WRITING_VERDICTS.get(_str(data.get("verdict")).lower())
    errors = []
    for e in data.get("errors") or data.get("corrections") or []:
        if not isinstance(e, dict):
            continue
        original = _str(e.get("original"))
        correction = _str(e.get("correction", e.get("corrected")))
        if not original or not correction:
            continue
        kind = _str(e.get("error_type")).lower()
        kind = _WRITING_ERROR_SYNONYMS.get(kind, kind)
        errors.append({
            "original": original, "correction": correction,
            "error_type": kind if kind in LANG_WRITING_ERROR_TYPES else "vocabulaire",
            "explanation": _str(e.get("explanation", e.get("reason"))),
        })
    corrected = _str(data.get("corrected"))
    if verdict is None or not corrected:
        return None
    return {"verdict": verdict, "errors": errors, "corrected": corrected, "praise": _str(data.get("praise"))}


# ── Accroche du sas d'entrée (services/lang_hook.py) ──────────────────────────
# Structure seulement : la longueur et la langue sont vérifiées par
# `lang_hook.validate_hook`.

_HOOK_QUOTES = {'"': '"', "«": "»", "“": "”"}


def parse_lang_episode_hook(raw: str | dict) -> dict | None:
    data = _load_json(raw)
    if not isinstance(data, dict):
        return None
    hook = _str(data.get("curiosity_hook", data.get("hook")))
    # Une phrase rendue entre guillemets : ils ne font pas partie de l'accroche.
    # Pas quand elle en contient d'autres (« non », dit-elle, « jamais »).
    inner = hook[1:-1]
    if len(hook) > 1 and _HOOK_QUOTES.get(hook[0]) == hook[-1] and hook[0] not in inner and hook[-1] not in inner:
        hook = inner.strip()
    return {"curiosity_hook": hook} if hook else None
