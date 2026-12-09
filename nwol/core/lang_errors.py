# core/lang_errors.py — Ce qu'est une erreur de langue réutilisable (lot G, G7).
#
# Pur : ni base, ni modèle. Une règle, deux lecteurs : services/lang_errors.py
# (les erreurs des corrections d'aujourd'hui) et la migration v51 (celles des
# expressions écrites corrigées avant elle). L'erreur vient d'une sortie du
# modèle : tout ce qui en est gardé est borné ici.
from __future__ import annotations

import re
import unicodedata

from config.settings import (
    LANG_ERROR_EXPLANATION_MAX_CHARS,
    LANG_ERROR_MAX_CHARS,
    LANG_ERROR_MIN_CHARS,
    LANG_ERROR_SENTENCE_MAX_CHARS,
    LANG_WRITING_ERROR_TYPES,
)

__all__ = ["BLANK", "usable", "sentence_of", "blanked", "clean_error"]

# Fin de phrase : ponctuation latine, chinoise et arabe ; une espace ou rien
# derrière (le chinois n'en met pas). Linéaire : un seul passage, sans retour.
_SENTENCE_END = re.compile(r"(?<=[.!?。！？؟])\s*")
BLANK = "____"


def _nfc(value) -> str:
    return unicodedata.normalize("NFC", str(value or "")).strip()


def usable(original: str, correction: str) -> bool:
    """Un passage fautif et sa correction qu'on peut proposer en choix : ni vides,
    ni trop longs (au-delà, ce n'est plus une « forme »), et différents."""
    return (
        LANG_ERROR_MIN_CHARS <= len(original) <= LANG_ERROR_MAX_CHARS
        and LANG_ERROR_MIN_CHARS <= len(correction) <= LANG_ERROR_MAX_CHARS
        and original.strip() != correction.strip()
    )


def _window(sentence: str, passage: str) -> str:
    """La phrase bornée, coupée AUTOUR du passage : le trou reste dedans."""
    limit = LANG_ERROR_SENTENCE_MAX_CHARS
    if len(sentence) <= limit:
        return sentence
    at = sentence.find(passage) if passage else -1
    if at < 0:
        return sentence[:limit].rstrip() + "…"
    start = max(0, min(at - (limit - len(passage)) // 2, len(sentence) - limit))
    end = start + limit
    return ("…" if start else "") + sentence[start:end].strip() + ("…" if end < len(sentence) else "")


def sentence_of(text: str, passage: str) -> str:
    """La phrase du texte qui contient `passage` ; à défaut, le début du texte."""
    text = _nfc(text)
    for sentence in _SENTENCE_END.split(text):
        if passage and passage in sentence:
            return _window(sentence.strip(), passage)
    return _window(text, passage)


def blanked(sentence: str, original: str) -> str:
    """La phrase, le passage fautif remplacé par un trou (sa première occurrence)."""
    return sentence.replace(original, BLANK, 1) if original and original in sentence else sentence


def clean_error(error, text: str) -> dict | None:
    """Une erreur de correction gardée comme exercice, ou None.

    `original` est le passage tel que l'apprenant l'a écrit (la correction d'un
    écrit le vérifie, lang_writing.validate_feedback) ; `correction` ou
    `corrected` (production courte) ; `explanation` ou `reason`. Le type
    d'erreur est celui du vocabulaire fermé, sinon vide."""
    if not isinstance(error, dict):
        return None
    original = _nfc(error.get("original"))
    correction = _nfc(error.get("correction") or error.get("corrected"))
    if not usable(original, correction):
        return None
    explanation = " ".join(str(error.get("explanation") or error.get("reason") or "").split())
    error_type = str(error.get("error_type") or "").strip()
    return {
        "original": original,
        "correction": correction,
        "explanation": explanation[:LANG_ERROR_EXPLANATION_MAX_CHARS],
        "error_type": error_type if error_type in LANG_WRITING_ERROR_TYPES else "",
        "sentence": sentence_of(text, original),
    }
