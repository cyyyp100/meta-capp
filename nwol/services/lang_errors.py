# services/lang_errors.py — Les erreurs de l'apprenant deviennent des exercices (G7).
#
# Sources : la correction d'une expression écrite (`lang_writing.correct`, à
# l'état `ready`) et celle d'une production courte (`lang.correct_attempt`).
# Une erreur réutilisable (core/lang_errors.clean_error) est gardée dans
# `lang_error_items` avec son détail ; celle d'un écrit l'est aussi dans
# `lang_errors`, la table historique des points faibles, comme l'était déjà
# celle d'une production courte.
#
# Elle revient ensuite, sans aucun appel au modèle :
#   - à la page Quiz, matière = la langue (services/lang_quiz.py) ;
#   - dans les séances de reprise et de bilan, en items « la bonne forme »
#     notés par `lang_games.grade`.
from __future__ import annotations

import logging
import random

from config.settings import LANG_ERRORS_PER_RUN
from core.lang_errors import blanked, clean_error, whole_word_at
from db import lang_exercises as store

logger = logging.getLogger("services.lang_errors")

__all__ = ["record_errors", "on_writing_ready", "blank_inside_a_word", "error_items", "add_error_games"]


def blank_inside_a_word(language: str, sentence: str, original: str) -> bool:
    """Le trou de cette erreur tomberait-il dans un autre mot ? C'est le cas d'une
    erreur gardée avant que sa phrase se choisisse au mot entier : « Hola. » pour
    un « a » fautif donnerait « Hol____. ». Une telle erreur n'est servie nulle
    part en texte à trous. Le chinois, sans espaces, n'est jamais concerné.
    Une règle, trois lecteurs : les séances (`error_items`), la page Quiz
    (services/lang_quiz.py) et « Retrouvailles » (services/lang_reunion.py)."""
    from services.lang_progress import family

    if not original or not isinstance(sentence, str) or original not in sentence:
        return False
    return family(language) != "hanzi" and whole_word_at(sentence, original) < 0


def record_errors(profile: dict, language: str, errors: list, text: str, *, source: str,
                  source_id: int | None = None, lesson_n: int = 0, legacy: bool = True) -> int:
    """Garde les erreurs corrigées d'un texte. Renvoie le nombre retenu.

    `legacy` : écrire aussi la table historique `lang_errors` (points faibles) ;
    la production courte le fait déjà elle-même. Best-effort : une erreur
    d'écriture en base ne casse jamais une correction."""
    from db.lang_db import save_lang_error

    kept = 0
    for raw in errors or []:
        error = clean_error(raw, text)
        if error is None:
            continue
        try:
            if legacy:
                save_lang_error(profile["id"], lesson_n, error["error_type"] or "production", error["original"],
                                error["sentence"])
            store.upsert_error(
                profile["id"], language, original=error["original"], correction=error["correction"],
                explanation=error["explanation"], sentence=error["sentence"], error_type=error["error_type"],
                source=source, source_id=source_id,
            )
            kept += 1
        except Exception:  # pragma: no cover - best-effort
            logger.debug("Erreur de langue non enregistrée", exc_info=True)
    if kept:
        logger.info("%d erreur(s) de %s gardée(s) en exercices (%s)", kept, language, source)
    return kept


def on_writing_ready(writing_id: int) -> int:
    """La correction d'une expression écrite est prête : ses erreurs deviennent
    des exercices. Best-effort, appelé par `lang_writing.correct`."""
    try:
        from db import lang_episode_db
        from db.lang_db import get_lang_profile_by_id

        writing = lang_episode_db.get_writing(writing_id) or {}
        profile = get_lang_profile_by_id(writing.get("profile_id")) or {}
        feedback = writing.get("feedback") or {}
        if not profile or not isinstance(feedback, dict):
            return 0
        episode = lang_episode_db.get_episode(writing["episode_id"]) if writing.get("episode_id") else None
        return record_errors(profile, profile["language"], feedback.get("errors") or [], writing.get("text") or "",
                             source="writing", source_id=writing_id,
                             lesson_n=int((episode or {}).get("episode_n") or 0))
    except Exception:  # pragma: no cover - best-effort
        logger.debug("Erreurs de l'écrit %s non reprises", writing_id, exc_info=True)
        return 0


# ── Items « la bonne forme » des séances ─────────────────────────────────────


def error_items(profile_id: int, *, seed: int, limit: int = LANG_ERRORS_PER_RUN, prefix: str = "erreurs") -> list[dict]:
    """Items `bonne_forme` tirés des erreurs : la phrase de l'apprenant, le
    passage fautif masqué, la correction et la forme fautive en choix, son
    explication dessous. Même format que les items du texte (`prompt.sentence`,
    `prompt.translation`) : `Games.tsx` les affiche sans rien savoir de leur
    origine."""
    rng = random.Random(seed)
    items = []
    for e in store.list_errors(profile_id, limit=limit):
        if blank_inside_a_word(e["language"], e["sentence"], e["original"]):
            continue
        options = [e["correction"], e["original"]]
        rng.shuffle(options)
        items.append({
            "ref": f"{prefix}.{e['id']}", "kind": "bonne_forme",
            "prompt": {"source": "error", "sentence": blanked(e["sentence"], e["original"]),
                       "translation": e.get("explanation") or ""},
            "options": options, "expected": e["correction"], "lexemes": [], "units": [],
        })
    return items


def add_error_games(plan: dict, profile: dict, *, run_seed: int) -> None:
    """Reprise et bilan : une partie « la bonne forme » tirée des erreurs,
    ajoutée à l'étape `jeux` (créée au besoin, avant les cartes et l'au revoir).
    Rien sans erreur."""
    from services import lang_runs

    items = error_items(profile["id"], seed=run_seed)
    if not items:
        return
    lang_runs._register_items(plan, "jeux", items)
    game = {"kind": "bonne_forme", "ease": 2, "items": items, "source": "errors"}
    steps = plan["steps"]
    for step in steps:
        if step.get("key") == "jeux":
            step.setdefault("games", []).append(game)
            return
    steps.append(lang_runs._step("jeux", games=[game]))
