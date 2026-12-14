# services/lang_quiz.py — Des questions de langue pour la page Quiz, sans IA (G7).
#
# La page Quiz ne proposait rien pour une langue : aucune question de lecture ne
# porte sur l'espagnol qu'on apprend, et le catalogue statique non plus. Ce
# module en construit, de façon DÉTERMINISTE, à partir de ce que l'apprenant a
# vraiment rencontré :
#   - `error_detection` (QCM) : ses propres erreurs, la phrase où il les a
#     faites, la forme fautive parmi les choix (services/lang_errors.py) ;
#   - « la bonne forme » (QCM) : une case du tableau de formes des leçons des
#     points introduits ou consolidés (`lang_point_lesson`) ;
#   - `ordering` : un exemple de ces leçons, à remettre en ordre ;
#   - le vocabulaire du lexique (QCM), en complément.
# Les verdicts sont objectifs (`assistant.objective_verdict`) : aucun appel au
# modèle, ni pour poser ni pour corriger. La copie du SERVEUR fait foi à la
# correction (identifiants décalés de LANG_QUIZ_ID_OFFSET) : ce que le client
# renvoie comme bonne réponse est ignoré.
#
# Branché sur `services/quiz.py` en trois points : le vivier de `build_quiz`, la
# question stockée de `evaluate_quiz_answer`, l'effectif de `list_subjects`.
from __future__ import annotations

import logging
import random
from itertools import zip_longest

from config import question_types
from config.settings import LANG_QUIZ_ID_OFFSET, LANG_QUIZ_ID_SPAN, LANG_QUIZ_POOL, LANG_QUIZ_VOCAB_MAX
from core.answers import normalize_text
from core.lang_errors import blanked
from db import lang_exercises as store
from services.lang_errors import blank_inside_a_word
from i18n import t_in

logger = logging.getLogger("services.lang_quiz")

__all__ = ["quiz_items", "stored_question", "on_verdict", "add_counts", "candidates"]


def _profile(user_id: int, language: str) -> dict | None:
    from db.lang_db import get_lang_profile

    return get_lang_profile(user_id, language)


def _explain(profile: dict) -> str:
    from services.lang_episodes import explain_lang_of

    return explain_lang_of(profile)


def _distinct(a: str, b: str) -> bool:
    """Deux choix que la correction sait départager (casse, espaces et
    ponctuation finale ignorés, comme `objective_verdict`)."""
    return normalize_text(a) != normalize_text(b)


def _distractors(answer: str, pool: list[str], rng: random.Random, n: int) -> list[str]:
    """`n` formes du vivier, différentes de la réponse, les plus proches en
    longueur d'abord (une forme de 2 lettres contre une de 12 se devine)."""
    seen = {normalize_text(answer)}
    unique = []
    for form in pool:
        form = (form or "").strip()
        if form and normalize_text(form) not in seen:
            seen.add(normalize_text(form))
            unique.append(form)
    rng.shuffle(unique)
    unique.sort(key=lambda f: abs(len(f) - len(answer)))
    return unique[:n]


def _qcm(answer: str, wrong: list[str], rng: random.Random) -> list[str] | None:
    options = [answer]
    for w in wrong:
        if all(_distinct(w, o) for o in options):
            options.append(w)
    if len(options) < 4:
        return None
    options = options[:4]
    rng.shuffle(options)
    return options


def _balanced(found: list[dict], limit: int) -> list[dict]:
    """Au plus `limit` questions, prises tour à tour dans chaque sorte : cent
    erreurs ne doivent pas évincer les formes, l'ordre et le vocabulaire."""
    by_kind: dict[str, list[dict]] = {}
    for c in found:
        by_kind.setdefault(c["kind"], []).append(c)
    out: list[dict] = []
    for row in zip_longest(*by_kind.values()):
        out.extend(c for c in row if c is not None)
        if len(out) >= limit:
            break
    return out[:limit]


def candidates(profile: dict, language: str) -> list[dict]:
    """Les questions qu'on peut poser à ce profil, sans écrire en base :
    `{source_ref, kind, question_type, question, choices, answer}`, au plus
    LANG_QUIZ_POOL, équilibrées entre les sortes."""
    from db import lang_episode_db
    from services import lang_point_lesson as lessons

    lang = _explain(profile)
    rng = random.Random(profile["id"])
    lexicon = list(lang_episode_db.get_lexicon(profile["id"]).values())
    errors = store.list_errors(profile["id"], limit=LANG_QUIZ_POOL)
    forms_pool = [e["correction"] for e in errors] + [e["original"] for e in errors] + [x["form"] for x in lexicon]
    out: list[dict] = []

    for e in errors:
        if not _distinct(e["original"], e["correction"]):
            continue  # « Hoy » / « Hoy! » : la correction ne départage pas la ponctuation finale
        if blank_inside_a_word(language, e["sentence"], e["original"]):
            continue
        wrong = [e["original"], *_distractors(e["correction"], [f for f in forms_pool if f != e["original"]], rng, 2)]
        choices = _qcm(e["correction"], wrong, rng)
        if choices:
            out.append({
                "source_ref": f"error:{e['id']}", "kind": "error_detection", "question_type": "qcm",
                "question": t_in(lang, "lang_quiz.error", sentence=blanked(e["sentence"], e["original"]),
                                 original=e["original"]),
                "choices": choices, "answer": e["correction"],
            })

    progress = lang_episode_db.get_program_progress(profile["id"])
    ordering_min, ordering_max = question_types.choice_bounds("ordering")
    for point_id, row in sorted(progress.items()):
        if row.get("status") not in ("introduit", "consolide"):
            continue
        found = lessons.lesson_for(language, point_id, lang)
        lesson = (found or {}).get("lesson") or {}
        # Une leçon peut venir de la base (écrite par le modèle) : une case
        # qui n'est pas du texte est passée, jamais la page Quiz entière.
        forms = lesson.get("forms") if isinstance(lesson.get("forms"), dict) else {}
        columns = forms.get("columns") if isinstance(forms.get("columns"), list) else []
        rows = [r for r in (forms.get("rows") if isinstance(forms.get("rows"), list) else []) if isinstance(r, list)]
        for c in range(1, len(columns)):
            column = [r[c] for r in rows if c < len(r) and isinstance(r[c], str) and r[c]]
            for r_i, r in enumerate(rows):
                answer = r[c] if c < len(r) else ""
                if not isinstance(answer, str) or not answer.strip():
                    continue
                choices = _qcm(answer, _distractors(answer, column, rng, 3), rng)
                if choices:
                    out.append({
                        "source_ref": f"form:{point_id}:{r_i}:{c}", "kind": "bonne_forme", "question_type": "qcm",
                        "question": t_in(lang, "lang_quiz.form", cue=f"{r[0]} · {columns[c]}"),
                        "choices": choices, "answer": answer,
                    })
        examples = lesson.get("examples") if isinstance(lesson.get("examples"), list) else []
        for i, example in enumerate(examples):
            if not isinstance(example, dict) or not isinstance(example.get("text"), str):
                continue
            tokens = lessons._order_tokens(language, example["text"])
            if not ordering_min <= len(tokens) <= ordering_max or len(set(tokens)) != len(tokens):
                continue  # l'interface compare des étiquettes : deux mots identiques seraient indiscernables
            out.append({
                "source_ref": f"order:{point_id}:{i}", "kind": "ordering", "question_type": "ordering",
                "question": t_in(lang, "lang_quiz.ordering", translation=example.get("translation") or ""),
                "choices": tokens, "answer": " ".join(tokens),
            })

    words = [x for x in lexicon if (x.get("lemma_translation") or x.get("translation")) and x.get("episodes_seen")]
    words.sort(key=lambda x: (x.get("acquired_at") is not None, -int(x.get("recognitions_ko") or 0), x["lemma"]))
    meanings = [x.get("lemma_translation") or x.get("translation") for x in words]
    for x in words[:LANG_QUIZ_VOCAB_MAX]:
        answer = x.get("lemma_translation") or x.get("translation")
        choices = _qcm(answer, _distractors(answer, meanings, rng, 3), rng)
        if choices:
            out.append({
                "source_ref": f"vocab:{x['lemma']}", "kind": "vocab", "question_type": "qcm",
                "question": t_in(lang, "lang_quiz.vocab", word=x["lemma"]),
                "choices": choices, "answer": answer,
            })
    return _balanced(out, LANG_QUIZ_POOL)


def _as_quiz_question(item_id: int, subject: str, candidate: dict) -> dict:
    return {
        "id": LANG_QUIZ_ID_OFFSET + item_id,
        "question": candidate["question"],
        "choices": candidate["choices"],
        "answer": candidate["answer"],
        "question_type": candidate["question_type"],
        "category": subject,
        "document": None, "document_id": None, "chapter_title": None,
        "source_context": "", "course_context": "",
        "source": "lang",
    }


def quiz_items(subject: str | None, count: int, user_id: int) -> list[dict]:
    """Jusqu'à `count` questions de la langue `subject`, tirées comme les
    autres (exposition, réussite). Rien pour une discipline."""
    from config.subjects import is_language

    if count <= 0 or not subject or not is_language(subject):
        return []
    profile = _profile(user_id, subject)
    if not profile:
        return []
    try:
        questions = []
        for c in candidates(profile, subject):
            item_id = store.upsert_quiz_item(
                profile["id"], subject, source_ref=c["source_ref"], kind=c["kind"],
                question_type=c["question_type"], question=c["question"], choices=c["choices"], answer=c["answer"],
            )
            if item_id < LANG_QUIZ_ID_SPAN:
                questions.append(_as_quiz_question(item_id, subject, c))
        from services import quiz

        return quiz._pick(questions, [], count, user_id)
    except Exception:  # pragma: no cover - best-effort : le quiz reste jouable
        logger.warning("Questions de langue %s indisponibles", subject, exc_info=True)
        return []


def _local_id(question_id) -> int | None:
    try:
        qid = int(question_id)
    except (TypeError, ValueError):
        return None
    if LANG_QUIZ_ID_OFFSET <= qid < LANG_QUIZ_ID_OFFSET + LANG_QUIZ_ID_SPAN:
        return qid - LANG_QUIZ_ID_OFFSET
    return None


def stored_question(question_id) -> dict:
    """La question telle qu'on l'a posée (réponse et choix du SERVEUR, jamais
    ceux que renvoie le client), ou {} si l'id n'en désigne aucune."""
    local = _local_id(question_id)
    if local is None:
        return {}
    item = store.get_quiz_item(local) or {}
    if not item:
        return {}
    return {"question": item["question"], "answer": item["answer"], "choices": item["choices"],
            "question_type": item["question_type"], "source_context": ""}


def on_verdict(question_id, verdict: str) -> None:
    """Une erreur réussie en quiz recule dans la file, une erreur ratée revient plus vite."""
    local = _local_id(question_id)
    if local is None:
        return
    try:
        ref = (store.get_quiz_item(local) or {}).get("source_ref") or ""
        if ref.startswith("error:"):
            store.bump_error_quiz(int(ref.split(":", 1)[1]), right=verdict == "correct")
    except Exception:  # pragma: no cover - best-effort
        logger.debug("Compteur de quiz de l'erreur non mis à jour", exc_info=True)


def add_counts(counts: dict[str, int], user_id: int) -> dict[str, int]:
    """L'effectif d'une langue compte ses questions de langue (sans quoi le
    sélecteur du quiz ne la propose pas)."""
    from config.subjects import is_language
    from services.subjects import owned_subjects

    out = dict(counts)
    for subject in owned_subjects(user_id):
        if not is_language(subject):
            continue
        profile = _profile(user_id, subject)
        if profile:
            try:
                out[subject] = out.get(subject, 0) + len(candidates(profile, subject))
            except Exception:  # pragma: no cover - best-effort
                logger.debug("Effectif des questions de langue %s ignoré", subject, exc_info=True)
    return out
