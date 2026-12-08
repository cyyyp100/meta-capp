# core/answers.py — Rattacher une réponse attendue aux propositions d'un QCM
#
# Une seule règle, partagée par la lecture de la question (llm/schema_json :
# un QCM dont la bonne réponse n'est aucune des propositions est écarté, B7) et
# sa correction (services/assistant.objective_verdict).
from __future__ import annotations


def normalize_text(value: str) -> str:
    return " ".join((value or "").split()).strip(" .;:!?").casefold()


def same_text(left: str, right: str) -> bool:
    return bool(normalize_text(left)) and normalize_text(left) == normalize_text(right)


def resolve_expected_choice(expected_answer: str, choices: list[str]) -> str:
    """La bonne proposition, telle qu'elle figure dans `choices`, ou "".

    Le LLM désigne parfois la réponse par sa lettre ("B"), parfois en la recopiant
    avec sa puce ("B) 12 m/s"). Si rien ne se rattache aux propositions, on
    renonce plutôt que de sanctionner à tort."""
    expected = (expected_answer or "").strip()
    if not expected or not choices:
        return ""
    for choice in choices:
        if same_text(choice, expected):
            return str(choice)
    letter = expected.rstrip(").").strip()
    if len(letter) == 1 and letter.isalpha():
        index = ord(letter.upper()) - ord("A")
        if 0 <= index < len(choices):
            return str(choices[index])
    normalized = normalize_text(expected)
    matches = [c for c in choices if normalize_text(str(c)) and normalize_text(str(c)) in normalized]
    return str(matches[0]) if len(matches) == 1 else ""
