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

__all__ = ["BLANK", "usable", "whole_word_at", "window", "sentence_of", "blanked", "clean_error"]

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


def _wordy(ch: str) -> bool:
    return unicodedata.category(ch)[0] in "LNM"


def whole_word_at(sentence: str, passage: str) -> int:
    """La position de la première occurrence de `passage` qui soit un mot entier
    — ni lettre ni chiffre collés de part et d'autre —, ou -1. Le « a » fautif
    de « Hola. Mañana a las ocho » est le mot seul, ni celui de « Hola » ni ceux
    de « Mañana »."""
    if not passage:
        return -1
    at = sentence.find(passage)
    while at >= 0:
        end = at + len(passage)
        if (at == 0 or not _wordy(sentence[at - 1])) and (end == len(sentence) or not _wordy(sentence[end])):
            return at
        at = sentence.find(passage, at + 1)
    return -1


def _position(sentence: str, passage: str) -> int:
    """Le passage en mot entier ; sinon sa première occurrence (le chinois n'a
    pas d'espaces : tout y est « collé »), ou -1."""
    at = whole_word_at(sentence, passage)
    return at if at >= 0 else (sentence.find(passage) if passage else -1)


def window(sentence: str, passage: str, limit: int = LANG_ERROR_SENTENCE_MAX_CHARS) -> str:
    """La phrase bornée à `limit` caractères, coupée AUTOUR du passage : le trou
    reste dedans (« Retrouvailles », lot J, la coupe plus court)."""
    if len(sentence) <= limit:
        return sentence
    at = _position(sentence, passage)
    if at < 0:
        return sentence[:limit].rstrip() + "…"
    start = max(0, min(at - (limit - len(passage)) // 2, len(sentence) - limit))
    end = start + limit
    return ("…" if start else "") + sentence[start:end].strip() + ("…" if end < len(sentence) else "")


def sentence_of(text: str, passage: str) -> str:
    """La phrase du texte qui contient `passage`, en mot entier d'abord (« Hola. »
    contient bien un « a », mais ce n'est pas le fautif), puis telle quelle ; à
    défaut, le début du texte."""
    text = _nfc(text)
    sentences = [sentence.strip() for sentence in _SENTENCE_END.split(text)]
    for sentence in sentences:
        if whole_word_at(sentence, passage) >= 0:
            return window(sentence, passage)
    for sentence in sentences:
        if passage and passage in sentence:
            return window(sentence, passage)
    return window(text, passage)


def blanked(sentence: str, original: str) -> str:
    """La phrase, le passage fautif remplacé par un trou : sa première occurrence
    qui soit un mot entier (dans « Mañana a las ocho », le « a » fautif est le
    second), sinon la première tout court (le chinois n'a pas d'espaces)."""
    at = _position(sentence, original)
    if at < 0:
        return sentence
    return sentence[:at] + BLANK + sentence[at + len(original):]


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
