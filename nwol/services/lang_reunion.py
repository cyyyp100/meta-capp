# services/lang_reunion.py — « Retrouvailles », le défi de vocabulaire du jour (lot J).
#
# Chaque jour, par langue, quelques mots que l'apprenant a déjà croisés : des
# mots de son lexique (rencontrés dans ses épisodes) et, au plus
# LANG_REUNION_ERROR_WORDS, des formes qu'il avait mal écrites (G7). Chacun se
# présente par un indice : son sens, celui de sa carte (`lang_progress.card_face`
# — le lemme et le sens du lemme, jamais la traduction d'une forme conjuguée), ou
# la phrase où il s'était trompé, le passage fautif masqué. Il le retrouve en
# l'écrivant. Chaque essai manqué dévoile une lettre de plus, le dernier dévoile
# le mot. Les accents comptent, comme partout dans les langues (« esta » n'est
# pas « está ») ; un essai juste aux accents près ne coûte rien, il est signalé.
# Un autre mot du lexique de même sens est juste aussi (« ser », « estar » :
# « être »). En mandarin, le pinyin sans les tons vaut les caractères.
#
# Ni grille, ni couleur par lettre, ni série de jours : un jour sans défi ne
# coûte rien (F1). Aucun modèle, ni pour choisir, ni pour corriger, et rien ne
# sort de la machine. La réponse d'un mot reste côté serveur tant qu'il n'est ni
# retrouvé ni perdu.
#
# Ce que le défi apprend au reste : un mot du lexique retrouvé compte une
# reconnaissance, un mot perdu un échec (C6, comme une réponse aux jeux d'une
# séance) ; une erreur retrouvée recule dans sa file, perdue elle revient plus
# vite (G7).
#
# Tout ce qui est lu en base est une entrée non fiable : le lexique et les
# erreurs sont des sorties du modèle, et une sauvegarde restaurée a pu tout
# écrire, défis compris. Tout est borné à la lecture (settings, « Lot J »).
from __future__ import annotations

import json
import logging
import random
import threading
import unicodedata
from datetime import date, timedelta

from config.settings import (
    LANG_ERROR_EXPLANATION_MAX_CHARS,
    LANG_ERROR_MAX_CHARS,
    LANG_ERROR_SENTENCE_MAX_CHARS,
    LANG_REUNION_ANSWER_MAX_CHARS,
    LANG_REUNION_ATTEMPTS,
    LANG_REUNION_ERROR_POOL,
    LANG_REUNION_ERROR_WORDS,
    LANG_REUNION_HINT_MAX_CHARS,
    LANG_REUNION_MAX_LEN,
    LANG_REUNION_MIN_LEN,
    LANG_REUNION_MIN_WORDS,
    LANG_REUNION_REPEAT_DAYS,
    LANG_REUNION_STORED_MAX_CHARS,
    LANG_REUNION_SYNONYMS_MAX,
    LANG_REUNION_WORDS,
)
from core.answers import normalize_text
from core.lang_errors import BLANK, blanked, usable, window
from db import lang_reunions as store

logger = logging.getLogger("services.lang_reunion")

__all__ = ["ReunionError", "today", "start", "answer", "give_up", "view"]

# Mono-processus (CLAUDE.md) : un verrou suffit pour qu'un mot ne change d'état
# qu'une fois, et que ses effets (compteurs du lexique, file des erreurs) ne
# s'appliquent qu'une fois, même si deux essais arrivent ensemble.
_LOCK = threading.Lock()
_KINDS = ("lexicon", "error")
_STATES = ("open", "found", "lost")
# Entre deux lettres d'un mot jouable, au plus un de ces signes (« por favor »,
# « porte-monnaie », « don't »).
_JOINERS = {" ", "'", "’", "-"}


class ReunionError(ValueError):
    """Refus du défi ; `code` dit lequel (le routeur en fait un statut HTTP)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# ── Textes et clés ───────────────────────────────────────────────────────────


def _family(language: str) -> str:
    from services.lang_progress import family

    return family(language)


def _int(value) -> int:
    """Un compteur lu en base : SQLite n'impose pas le type d'une colonne, et une
    sauvegarde restaurée peut y avoir mis n'importe quoi."""
    return value if type(value) is int else 0


def _clip(value, limit: int) -> str:
    """Une chaîne venue de la base ou du modèle : NFC, espaces resserrés, au plus
    `limit` caractères (coupée d'un « … »). Autre chose qu'une chaîne : vide."""
    if not isinstance(value, str):
        return ""
    text = " ".join(unicodedata.normalize("NFC", value[: limit * 4]).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _clean_typed(value) -> str:
    """Une réponse tapée : bornée, espaces resserrés, sans la ponctuation qui
    l'entoure (« ¿callar? », « callar. ») — ce n'est pas une faute de vocabulaire."""
    text = _clip(value, LANG_REUNION_ANSWER_MAX_CHARS * 2)
    start, end = 0, len(text)
    while start < end and unicodedata.category(text[start])[0] in "PSZ":
        start += 1
    while end > start and unicodedata.category(text[end - 1])[0] in "PSZ":
        end -= 1
    return text[start:end][:LANG_REUNION_ANSWER_MAX_CHARS]


def _exact(language: str, text: str) -> str:
    """Clé d'identité d'un mot, celle du glossaire : casse ignorée, accents gardés."""
    from services.lang_episodes import _match_key

    return _match_key(language, text)


def _loose(language: str, text: str) -> str:
    """Clé tolérante (sans accents) : un essai qui n'y diffère pas est « presque »."""
    from services.lang_episodes import _loose_key

    return _loose_key(language, text)


def _has_han(text: str) -> bool:
    from services.lang_mandarin import is_han

    return any(is_han(ch) for ch in text)


def _pinyin_key(text: str) -> str:
    """Le pinyin comparé : minuscules, sans tons ni tréma (« lǜ », « lü », « lv »
    donnent « lu »), sans espaces, séparateurs ni chiffres de ton."""
    out = []
    for ch in unicodedata.normalize("NFD", (text or "").casefold()):
        if unicodedata.category(ch) == "Mn" or ch in _JOINERS or ch in "·" or ch.isdigit():
            continue
        out.append(ch)
    return "".join(out).replace("v", "u")


def _key(language: str, text: str) -> str:
    """La clé d'une écriture, tapée ou attendue. En mandarin, des caractères se
    comparent tels quels, le reste comme du pinyin."""
    if _family(language) == "hanzi" and not _has_han(text):
        return "pinyin:" + _pinyin_key(text)
    return _exact(language, text)


def _letters(text: str) -> int:
    return sum(1 for ch in text if unicodedata.category(ch)[0] == "L")


def _spelled(text: str) -> bool:
    """Des lettres (accents compris) et, entre deux lettres, au plus un signe de
    `_JOINERS` : ni chiffre, ni ponctuation, ni symbole (« Catch-22 », « Hoy! »)."""
    after_joiner = True  # pas de signe en tête
    for ch in text:
        if unicodedata.category(ch)[0] in "LM":
            after_joiner = False
        elif ch in _JOINERS and not after_joiner:
            after_joiner = True
        else:
            return False
    return bool(text) and not after_joiner


def _han_pinyin(text: str) -> str:
    """Le pinyin (avec les tons) d'un mot en caractères, calculé ; vide sans pypinyin."""
    from services import lang_mandarin as mandarin

    found = mandarin.token_pinyin(text)
    return " ".join(s["mark"] for s in found["syllables"]) if found and found["syllables"] else ""


def _target(language: str, answer: str, pron: str = "") -> dict | None:
    """Ce qui se dévoile d'un mot (`reveal`), sa taille affichée (`size`, `unit`)
    et, en mandarin, son pinyin, accepté à la place des caractères. None si le mot
    n'est pas jouable : écrit avec autre chose que des lettres, ou hors des bornes
    LANG_REUNION_MIN_LEN–MAX_LEN (comptées sur ce qui se dévoile)."""
    fam = _family(language)
    extra: dict = {}
    if fam == "hanzi":
        from services.lang_mandarin import is_han

        if not answer or not all(is_han(ch) for ch in answer):
            return None
        # Calculé (comme la prononciation des cartes) ; celui du lexique en repli.
        pinyin = _han_pinyin(answer) or _clip(pron, LANG_REUNION_ANSWER_MAX_CHARS)
        reveal = _pinyin_key(pinyin)
        if not (reveal.isascii() and reveal.isalpha()):
            return None
        count, size, unit = len(reveal), len(answer), "characters"
        extra["pinyin"] = pinyin
    elif fam == "arabe":
        from services.lang_arabic import is_arabic_letter, strip_harakat

        reveal = strip_harakat(answer)
        words = reveal.split(" ")
        if not all(word and all(is_arabic_letter(ch) for ch in word) for word in words):
            return None
        count = size = sum(len(word) for word in words)
        unit = "letters"
    else:
        if not _spelled(answer):
            return None
        reveal = answer
        count = size = _letters(answer)
        unit = "letters"
    if not LANG_REUNION_MIN_LEN <= count <= LANG_REUNION_MAX_LEN:
        return None
    return {"reveal": reveal, "size": size, "unit": unit, **extra}


def _shown(word: dict, misses: int) -> str:
    """Le début du mot dévoilé après `misses` essais manqués : une lettre par essai,
    jamais toutes — le mot entier ne se dévoile qu'une fois perdu."""
    reveal = word["reveal"]
    letters = [i for i, ch in enumerate(reveal) if unicodedata.category(ch)[0] == "L"]
    count = min(misses, len(letters) - 1)
    return reveal[: letters[count - 1] + 1] if count > 0 else ""


def _gives_away(language: str, hint: str, answer: str) -> bool:
    """Un indice qui contient déjà le mot ne fait rien retrouver : un nom propre
    mal étiqueté (« Henderson » : « Henderson »), un mot qui se traduit par
    lui-même (« taxi »)."""
    from services.lang_text import words

    key = _loose(language, answer)
    hint_key = _loose(language, hint)
    return not key or key == hint_key or f" {key} " in f" {' '.join(words(hint_key))} "


# ── Les mots jouables ────────────────────────────────────────────────────────


def _lexicon_words(profile: dict, language: str) -> list[dict]:
    """Les mots du lexique qu'on peut faire retrouver : rencontrés dans un épisode,
    pas un nom propre, un sens connu (celui de la carte), jouables (`_target`)."""
    from db import lang_episode_db as lexicon
    from services.lang_progress import card_face

    fam = _family(language)
    out = []
    for row in lexicon.get_lexicon(profile["id"]).values():
        if _int(row.get("episodes_seen")) < 1 or row.get("pos") == "nom propre":
            continue
        face = card_face(language, {key: value if isinstance(value, str) else None for key, value in row.items()})
        answer = _clip(face.get("front"), LANG_REUNION_ANSWER_MAX_CHARS)
        hint = _clip(face.get("back"), LANG_REUNION_HINT_MAX_CHARS)
        if not answer or not hint or _gives_away(language, hint, answer):
            continue
        target = _target(language, answer, row.get("pron") if isinstance(row.get("pron"), str) else "")
        if target is None:
            continue
        # La prononciation montrée une fois le mot dévoilé : seulement celle que
        # l'appli calcule (pinyin, translittération arabe), pas celle du modèle.
        pron = target.get("pinyin", "") if fam == "hanzi" else (
            _clip(row.get("pron"), LANG_REUNION_HINT_MAX_CHARS) if fam == "arabe" else "")
        out.append({"kind": "lexicon", "source_id": _int(row.get("id")), "answer": answer, "hint": hint,
                    "pron": pron, **target, "_learning": row.get("acquired_at") is None})
    return out


def _error_words(profile: dict, language: str) -> list[dict]:
    """Les erreurs qu'on peut faire retrouver, les plus à retravailler d'abord
    (`list_errors`) : la bonne forme est jouable, et le passage fautif se masque
    dans sa phrase, sans que le trou tombe dans un autre mot
    (`lang_errors.blank_inside_a_word`)."""
    from db import lang_exercises
    from services.lang_errors import blank_inside_a_word

    out = []
    for e in lang_exercises.list_errors(profile["id"], limit=LANG_REUNION_ERROR_POOL):
        original = _clip(e.get("original"), LANG_ERROR_MAX_CHARS)
        correction = _clip(e.get("correction"), LANG_ERROR_MAX_CHARS)
        # Une phrase gardée par G7 tient dans sa borne (plus ses points de
        # suspension) ; plus longue, elle vient d'ailleurs : coupée avant tout examen.
        sentence = _clip(e.get("sentence"), LANG_ERROR_SENTENCE_MAX_CHARS * 2)
        if not usable(original, correction) or _exact(language, original) == _exact(language, correction):
            continue  # « Hoy » / « hoy » : la casse ne se joue pas ici
        if original not in sentence or blank_inside_a_word(language, sentence, original):
            continue  # rien à masquer, ou le trou tomberait dans un autre mot
        target = _target(language, correction)
        if target is None:
            continue
        # Deux caractères de marge : les points de suspension de la coupe.
        hole = window(blanked(sentence, original), BLANK, LANG_REUNION_HINT_MAX_CHARS - 2)
        out.append({"kind": "error", "source_id": _int(e.get("id")), "answer": correction, "sentence": hole,
                    "wrote": original, "pron": target.get("pinyin", ""),
                    "explanation": _clip(e.get("explanation"), LANG_ERROR_EXPLANATION_MAX_CHARS), **target})
    return out


def _recent(profile_id: int, language: str, day: str) -> set[tuple[str, int]]:
    """Les mots servis les LANG_REUNION_REPEAT_DAYS jours avant `day`."""
    since = (date.fromisoformat(day) - timedelta(days=LANG_REUNION_REPEAT_DAYS)).isoformat()
    served = set()
    for raw in store.words_between(profile_id, language, since, day, limit=LANG_REUNION_REPEAT_DAYS):
        for item in _load(raw)[:LANG_REUNION_WORDS]:
            word = _clean_word(item)
            if word:
                served.add((word["kind"], word["source_id"]))
    return served


def _pick(profile: dict, language: str, day: str) -> list[dict]:
    """Les mots du jour, au plus LANG_REUNION_WORDS : d'abord jusqu'à
    LANG_REUNION_ERROR_WORDS erreurs, puis des mots du lexique (pas encore acquis
    d'abord, dans un ordre tiré du jour) ; aucun mot servi ces
    LANG_REUNION_REPEAT_DAYS derniers jours, ni deux mots de même sens. Mélangés
    avec la graine du jour : le même jour donne le même défi."""
    recent = _recent(profile["id"], language, day)
    rng = random.Random(f"{profile['id']}:{language}:{day}")
    lexicon = _lexicon_words(profile, language)
    fresh = [w for w in lexicon if ("lexicon", w["source_id"]) not in recent]
    rng.shuffle(fresh)
    fresh.sort(key=lambda w: not w["_learning"])  # tri stable : l'ordre tiré reste dans chaque groupe
    errors = [w for w in _error_words(profile, language) if ("error", w["source_id"]) not in recent]

    chosen: list[dict] = []
    answers: set[str] = set()
    meanings: set[str] = set()
    taken_errors = 0
    for word in errors + fresh:
        if len(chosen) >= LANG_REUNION_WORDS:
            break
        if word["kind"] == "error" and taken_errors >= LANG_REUNION_ERROR_WORDS:
            continue
        answer_key = _exact(language, word["answer"])
        meaning = normalize_text(word.get("hint", ""))
        if answer_key in answers or (meaning and meaning in meanings):
            continue
        chosen.append(word)
        answers.add(answer_key)
        if meaning:
            meanings.add(meaning)
        taken_errors += word["kind"] == "error"

    # Un autre mot du lexique de même sens est juste aussi.
    by_meaning: dict[str, list[dict]] = {}
    for word in lexicon:
        by_meaning.setdefault(normalize_text(word["hint"]), []).append(word)
    for word in chosen:
        if word["kind"] != "lexicon":
            continue
        own = _exact(language, word["answer"])
        others = [o for o in by_meaning.get(normalize_text(word["hint"]), []) if _exact(language, o["answer"]) != own]
        accept: list[str] = []
        for other in others[:LANG_REUNION_SYNONYMS_MAX]:
            accept.append(other["answer"])
            if other.get("pinyin"):
                accept.append(other["pinyin"])
        word["accept"] = accept
    rng.shuffle(chosen)
    return [{key: value for key, value in w.items() if not key.startswith("_")} for w in chosen]


# ── Relecture d'un défi gardé ────────────────────────────────────────────────


def _load(raw) -> list:
    """Une liste JSON gardée en base, ou [] si elle est illisible ou démesurée."""
    if not isinstance(raw, str) or len(raw) > LANG_REUNION_STORED_MAX_CHARS:
        return []
    try:
        value = json.loads(raw)
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def _clean_word(raw) -> dict | None:
    """Un mot relu en base, chaque champ à sa place et à sa borne ; None s'il ne
    tient pas debout."""
    if not isinstance(raw, dict) or raw.get("kind") not in _KINDS or type(raw.get("source_id")) is not int:
        return None
    answer = _clip(raw.get("answer"), LANG_REUNION_ANSWER_MAX_CHARS)
    reveal = _clip(raw.get("reveal"), LANG_REUNION_ANSWER_MAX_CHARS)
    size = raw.get("size")
    if not answer or not reveal or type(size) is not int or not 0 < size <= LANG_REUNION_ANSWER_MAX_CHARS:
        return None
    accept = raw.get("accept") if isinstance(raw.get("accept"), list) else []
    return {
        "kind": raw["kind"], "source_id": raw["source_id"], "answer": answer, "reveal": reveal, "size": size,
        "unit": "characters" if raw.get("unit") == "characters" else "letters",
        "pinyin": _clip(raw.get("pinyin"), LANG_REUNION_ANSWER_MAX_CHARS),
        "accept": [a for a in (_clip(x, LANG_REUNION_ANSWER_MAX_CHARS)
                               for x in accept[: 2 * LANG_REUNION_SYNONYMS_MAX]) if a],
        "hint": _clip(raw.get("hint"), LANG_REUNION_HINT_MAX_CHARS),
        "sentence": _clip(raw.get("sentence"), LANG_REUNION_HINT_MAX_CHARS),
        "wrote": _clip(raw.get("wrote"), LANG_ERROR_MAX_CHARS),
        "explanation": _clip(raw.get("explanation"), LANG_ERROR_EXPLANATION_MAX_CHARS),
        "pron": _clip(raw.get("pron"), LANG_REUNION_HINT_MAX_CHARS),
    }


def _clean_progress(raw) -> dict:
    """La progression d'un mot relue en base (ou neuve) : état, essais manqués."""
    raw = raw if isinstance(raw, dict) else {}
    misses = max(0, min(_int(raw.get("misses")), LANG_REUNION_ATTEMPTS))
    state = raw.get("state") if raw.get("state") in _STATES else "open"
    if state == "open" and misses >= LANG_REUNION_ATTEMPTS:
        state = "lost"
    tries = raw.get("tries") if isinstance(raw.get("tries"), list) else []
    return {
        "state": state, "misses": misses,
        "tries": [t for t in (_clip(x, LANG_REUNION_ANSWER_MAX_CHARS) for x in tries[:LANG_REUNION_ATTEMPTS]) if t],
        "found_as": _clip(raw.get("found_as"), LANG_REUNION_ANSWER_MAX_CHARS),
    }


def _decode(row: dict) -> tuple[list[dict], list[dict]]:
    """Les mots d'un défi et leur progression, relus comme une entrée non fiable :
    au plus LANG_REUNION_WORDS, un mot malformé écarté avec sa progression."""
    raw_words = _load(row.get("words_json"))
    raw_progress = _load(row.get("progress_json"))
    words, progress = [], []
    for i, raw in enumerate(raw_words[:LANG_REUNION_WORDS]):
        word = _clean_word(raw)
        if word is not None:
            words.append(word)
            progress.append(_clean_progress(raw_progress[i] if i < len(raw_progress) else None))
    return words, progress


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def view(row: dict) -> dict:
    """Ce que voit l'interface. D'un mot ouvert : son indice, sa taille, ce qui en
    est dévoilé, ses essais manqués — jamais sa réponse. D'un mot retrouvé ou
    perdu : la réponse, sa prononciation et, pour une erreur, l'explication de sa
    correction (elle peut contenir la bonne forme : pas avant)."""
    language = str(row.get("language") or "")
    fam = _family(language)
    words, progress = _decode(row)
    items = []
    for index, (word, state) in enumerate(zip(words, progress)):
        item = {"index": index, "kind": word["kind"], "state": state["state"], "size": word["size"],
                "unit": word["unit"], "tries": state["tries"]}
        if word["kind"] == "lexicon":
            item["hint"] = word["hint"]
        else:
            item.update(sentence=word["sentence"], wrote=word["wrote"])
        if state["state"] == "open":
            item.update(shown=_shown(word, state["misses"]), attempts_left=LANG_REUNION_ATTEMPTS - state["misses"])
        else:
            item.update(answer=word["answer"], pron=word["pron"], found_as=state["found_as"])
            if word["kind"] == "error":
                item["explanation"] = word["explanation"]
        items.append(item)
    return {
        "id": row.get("id"), "language": language, "day": row.get("day"), "family": fam, "rtl": fam == "arabe",
        "status": "done" if all(state["state"] != "open" for state in progress) else "playing",
        "found": sum(state["state"] == "found" for state in progress), "total": len(items),
        "attempts": LANG_REUNION_ATTEMPTS, "words": items,
    }


# ── Le défi du jour ──────────────────────────────────────────────────────────


def _profile(language: str) -> dict | None:
    """Le profil de la langue, sans le créer. Une langue hors du feuilleton, ou
    fermée sur cette installation (V17), est refusée."""
    from db.lang_db import get_lang_profile
    from db.user import DEFAULT_USER_ID
    from services.lang_runs import is_pilot, unavailable_reason

    if not is_pilot(language) or unavailable_reason(language):
        raise ReunionError("language")
    return get_lang_profile(DEFAULT_USER_ID, language)


def _today() -> str:
    from services.lang_activity import study_date

    return study_date()


def today(language: str) -> dict:
    """Le défi du jour s'il a commencé ; sinon, combien de mots il aurait
    (`playable`) : l'accueil ne le propose qu'à partir de LANG_REUNION_MIN_WORDS.
    Lecture seule."""
    profile = _profile(language)
    out = {"reunion": None, "playable": 0, "min_words": LANG_REUNION_MIN_WORDS}
    if not profile:
        return out
    day = _today()
    row = store.get_for_day(profile["id"], language, day)
    if row:
        return {**out, "reunion": view(row), "playable": None}
    return {**out, "playable": len(_pick(profile, language, day))}


def start(language: str) -> dict:
    """Ouvre le défi du jour ; le même s'il existe déjà (un seul par jour et par
    langue). Refusé (`few_words`) sous LANG_REUNION_MIN_WORDS mots jouables."""
    profile = _profile(language)
    if not profile:
        raise ReunionError("few_words")
    day = _today()
    with _LOCK:
        row = store.get_for_day(profile["id"], language, day)
        if row is None:
            words = _pick(profile, language, day)
            if len(words) < LANG_REUNION_MIN_WORDS:
                raise ReunionError("few_words")
            row = store.create(profile["id"], language, day, words_json=_dumps(words),
                               progress_json=_dumps([_clean_progress(None) for _ in words]))
            logger.info("Retrouvailles %s du %s : %d mots", language, day, len(words))
    return view(row)


def _verdict(language: str, word: dict, state: dict, typed: str) -> str:
    """found, near (juste aux accents près), repeat (déjà essayé) ou miss."""
    key = _key(language, typed)
    if key in {_key(language, form) for form in (word["answer"], word["pinyin"], *word["accept"]) if form}:
        return "found"
    if key in {_key(language, tried) for tried in state["tries"]}:
        return "repeat"
    if _family(language) != "hanzi":
        loose = _loose(language, typed)
        if loose and loose in {_loose(language, form) for form in (word["answer"], *word["accept"])}:
            return "near"
    return "miss"


def _owned(profile_id: int, word: dict) -> bool:
    if word["kind"] == "lexicon":
        return store.lexeme_of(profile_id, word["source_id"])
    return store.error_of(profile_id, word["source_id"])


def _learn(profile_id: int, word: dict, *, found: bool) -> None:
    """Ce que le défi apprend au reste, une fois le mot retrouvé ou perdu : un
    mot du lexique compte une reconnaissance ou un échec (C6), une erreur recule
    ou avance dans sa file (G7). Seulement sur les mots du profil du défi.
    Best-effort : jamais il ne casse le jeu."""
    try:
        if not _owned(profile_id, word):
            return
        if word["kind"] == "lexicon":
            from db import lang_episode_db

            lang_episode_db.bump_lexeme(word["source_id"], ok=int(found), ko=int(not found))
        else:
            from db import lang_exercises

            lang_exercises.bump_error_quiz(word["source_id"], right=found)
    except Exception:  # pragma: no cover - best-effort
        logger.debug("Retrouvailles : compteurs du mot non mis à jour", exc_info=True)


def _play(reunion_id: int, index: int, typed: str | None) -> dict:
    with _LOCK:
        row = store.get(reunion_id)
        if not row:
            raise ReunionError("reunion")
        words, progress = _decode(row)
        if type(index) is not int or not 0 <= index < len(words):
            raise ReunionError("index")
        word, state = words[index], progress[index]
        if state["state"] != "open":
            raise ReunionError("resolved")
        language = str(row.get("language") or "")
        outcome = "lost" if typed is None else _verdict(language, word, state, typed)
        if outcome == "miss":
            state["misses"] += 1
            state["tries"].append(typed)
            if state["misses"] >= LANG_REUNION_ATTEMPTS:
                outcome = "lost"
        if outcome == "found":
            state["state"] = "found"
            # Retrouvé par un autre mot de même sens : on le dit, avec le mot attendu.
            own = {_key(language, form) for form in (word["answer"], word["pinyin"]) if form}
            state["found_as"] = "" if _key(language, typed) in own else typed
        elif outcome == "lost":
            state["state"] = "lost"
        if outcome in ("found", "lost", "miss"):
            store.save(reunion_id, words_json=_dumps(words), progress_json=_dumps(progress),
                       done=all(p["state"] != "open" for p in progress))
            row = store.get(reunion_id) or row
    if outcome in ("found", "lost"):
        _learn(_int(row.get("profile_id")), word, found=outcome == "found")
    return {"reunion": view(row), "outcome": outcome}


def answer(reunion_id: int, index: int, typed: str) -> dict:
    """Un essai sur le mot `index`. Renvoie le défi et ce que l'essai a donné :
    `found` (retrouvé), `near` (juste aux accents près : l'essai ne compte pas),
    `repeat` (déjà essayé : ne compte pas), `miss` (une lettre de plus se
    dévoile), `lost` (c'était le dernier essai : le mot se dévoile)."""
    typed = _clean_typed(typed)
    if not typed:
        raise ReunionError("empty")
    return _play(reunion_id, index, typed)


def give_up(reunion_id: int, index: int) -> dict:
    """« Je ne sais pas » : le mot se dévoile, compté perdu."""
    return _play(reunion_id, index, None)
