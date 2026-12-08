# test_hostile_inputs.py — Entrées hostiles : PDF importés et sorties du modèle (B5).
#
# Chaque piste du run-3 (§ B5 de NEEDS-VALIDATION.md) est reproduite ici sur une
# entrée hostile, et chaque borne de `config/settings.py` (section « Entrées
# hostiles ») a son test. Les mesures d'avant (2026-12-08, Apple M4) sont dans
# les docstrings : un test qui repasse sous l'ancien code échoue sur le temps.
#
# Les réécritures en temps linéaire gardent EXACTEMENT les correspondances
# d'avant : chacune est comparée à l'ancienne forme sur des entrées aléatoires.
import math
import random
import re
import threading
import time

import pytest

from config import settings
from core import document as chapters_mod
from core import math_text


def _elapsed(fn, *args) -> float:
    start = time.perf_counter()
    fn(*args)
    return time.perf_counter() - start


# ── Regex de réparation des formules (core/math_text.py) ───────────────────

_OLD_SCRIPTED_RUN = re.compile(
    r"(?<![$\\\w])"
    r"("
    r"(?:[A-Za-z]{1,3}(?:[_^](?:\{[^{}$\n]{1,40}\}|[A-Za-z0-9]{1,20}))+){1,5}"
    r")"
    r"(?![$\w])"
)
_OLD_PROSE_SUPERSCRIPT = re.compile(r"(?<![${\\])([A-Za-z]{5,})\s*\^\{?([1-9][0-9]?)\}?(?![A-Za-z0-9_{])")
_OLD_BARE_BRACKET = re.compile(r"([A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)?)\[(\d+)(?!\])")


def _random_strings(alphabet, count, max_len=14, seed=7):
    rnd = random.Random(seed)
    for _ in range(count):
        yield "".join(rnd.choice(alphabet) for _ in range(rnd.randint(1, max_len)))


def test_scripted_run_no_longer_backtracks_polynomially():
    """« a » + « _bc »×n + « _ . » : 60 ms à n = 40, 1,9 s à n = 80 avant (n⁵),
    GIL tenu. Une sortie du modèle de 600 caractères gelait le serveur."""
    hostile = "a" + "_bc" * 800 + "_ ."
    assert _elapsed(math_text._SCRIPTED_RUN_RE.search, hostile) < 0.2


def test_scripted_run_matches_exactly_as_before():
    alphabet = list("ab_^{}1 $.x\\") + ["ab", "_b", "^{", "_{a}", "^2"]
    for text in _random_strings(alphabet, 20000):
        old = [(m.start(), m.end()) for m in _OLD_SCRIPTED_RUN.finditer(text)]
        new = [(m.start(), m.end()) for m in math_text._SCRIPTED_RUN_RE.finditer(text)]
        assert new == old, text


def test_prose_superscript_matches_exactly_as_before_and_in_linear_time():
    alphabet = list("abcdefg ^{}12$\\x") + ["abcde", "^{1}", "^2"]
    for text in _random_strings(alphabet, 20000, max_len=16, seed=11):
        old = [(m.start(), m.end(), m.groups()) for m in _OLD_PROSE_SUPERSCRIPT.finditer(text)]
        new = [(m.start(), m.end(), m.groups()) for m in math_text._PROSE_WORD_OCR_SUPERSCRIPT_RE.finditer(text)]
        assert new == old, text
    # Un mot de 4 000 lettres sans `^` : relu depuis chaque lettre avant (250 ms).
    assert _elapsed(lambda: list(math_text._PROSE_WORD_OCR_SUPERSCRIPT_RE.finditer("a" * 4000))) < 0.05


def test_bare_bracket_matches_exactly_as_before_and_in_linear_time():
    alphabet = list("ab12_[]x ") + ["ab", "_a", "[1", "[12]", "1a"]
    for text in _random_strings(alphabet, 20000, max_len=16, seed=13):
        old = [(m.start(), m.end(), m.group(1)) for m in _OLD_BARE_BRACKET.finditer(text)]
        new = [(m.start(), m.end(), m.group(1)) for m in math_text._variable_bare_bracket_matches(text)]
        assert new == old, text
    assert _elapsed(lambda: list(math_text._variable_bare_bracket_matches("1a" * 2000))) < 0.05


def test_math_repair_stays_fast_on_hostile_fields():
    for hostile in ("a" * 4000, "1a" * 2000, "$a$ x^{1} " * 400, "a" + "_bc" * 1300):
        assert _elapsed(math_text.repair_common_inline_math_artifacts, hostile[:4000]) < 0.2


def test_math_repair_leaves_an_overlong_text_untouched(monkeypatch):
    monkeypatch.setattr(settings, "MATH_REPAIR_MAX_CHARS", 20)
    assert math_text.repair_common_inline_math_artifacts("x_i y_j") == "$x_i$ $y_j$"
    long_text = "x_i " * 10
    assert math_text.repair_common_inline_math_artifacts(long_text) == long_text


def test_math_repair_still_wraps_what_it_wrapped():
    repair = math_text.repair_common_inline_math_artifacts
    assert repair("soit x_{i}^{2} et a_b c_d") == "soit $x_{i}^{2}$ et $a_b$ $c_d$"
    assert repair("les gradients^{4} montrent") == "les gradients montrent"
    assert repair("la matrice d_k[3 vaut") == "la matrice $d_k$ vaut"


# ── JSON d'une sortie du modèle (llm/schema_json.py) ───────────────────────


def test_deeply_nested_json_is_invalid_not_a_crash():
    """`json.loads` lève RecursionError dès ~1 000 crochets : elle sortait de
    `_load_json`, qui n'attendait que JSONDecodeError."""
    from llm import schema_json

    assert schema_json._load_json("[" * 3000 + "]" * 3000) is None
    assert schema_json._load_json('{"a": ' * 3000 + "1" + "}" * 3000) is None


def test_balanced_json_extraction_is_bounded():
    from llm import schema_json

    hostile = "[" * 20000
    assert _elapsed(schema_json._extract_balanced_json_values, hostile) < 1.0
    assert schema_json._load_json('note [x] puis {"ok": true}') == {"ok": True}


# ── Chapitres (core/document.py, pdf_viewer/chapter_index.py) ──────────────


def _reference_normalize(chapters, page_count=None):
    """`normalize_chapter_list` d'avant B5 (dédoublonnage deux à deux, double
    boucle des fins de chapitre), sur les mêmes fonctions de nettoyage."""
    m = chapters_mod

    def equivalent(left, right):
        left_title = m._clean_chapter_title(str(left.get("title") or ""))
        right_title = m._clean_chapter_title(str(right.get("title") or ""))
        left_number = m._section_number(left_title)
        right_number = m._section_number(right_title)
        if left_number and right_number and left_number.casefold() == right_number.casefold():
            return True
        if m._coerce_positive_int(left.get("page_start"), 1) != m._coerce_positive_int(right.get("page_start"), 1):
            return False
        left_label = m._chapter_label_key(left_title)
        right_label = m._chapter_label_key(right_title)
        return bool(left_label and right_label and left_label == right_label)

    combined: list[dict] = []
    for chapter in chapters:
        title = m._clean_chapter_title(str(chapter.get("title") or ""))
        if not title or m._looks_like_metadata_chapter_title(title):
            continue
        candidate = {
            "title": title,
            "page_start": m._coerce_positive_int(chapter.get("page_start"), 1),
            "toc_level": m._heading_level_from_title(title) or m._coerce_positive_int(chapter.get("toc_level"), 1),
        }
        for index, current in enumerate(combined):
            if equivalent(current, candidate):
                if m._chapter_preference_score(candidate) > m._chapter_preference_score(current):
                    combined[index] = candidate
                break
        else:
            combined.append(candidate)
    combined = m._drop_leading_document_title_candidate(combined)
    combined = m._drop_toc_artifact_candidates(combined, page_count=page_count)
    combined = m._drop_pseudo_chapters_when_real_headings_exist(combined)
    if not combined:
        return []
    inferred = page_count or max(
        m._coerce_positive_int(chapter.get("page_end"), chapter.get("page_start", 1)) for chapter in chapters
    )
    combined.sort(key=lambda item: (item["page_start"], m._chapter_sort_number(item["title"]), item["toc_level"]))
    for index, entry in enumerate(combined):
        page_end = inferred
        for nxt in combined[index + 1 :]:
            if nxt["toc_level"] <= entry["toc_level"]:
                page_end = max(entry["page_start"], nxt["page_start"] - 1)
                break
        entry["page_end"] = page_end
    return combined


def test_chapter_dedup_is_the_same_as_before():
    rnd = random.Random(5)
    words = ["Introduction", "Méthode", "Résultats", "Annexe", "Conclusion", "Calcul", "Suites"]
    numbers = ["", "1 ", "1. ", "2 ", "2.1 ", "2.1. ", "A. ", "3 ", "Chapitre 2 : ", "Section 1.2 "]
    for _ in range(3000):
        raw = [
            {
                "title": rnd.choice(numbers) + " ".join(rnd.sample(words, rnd.randint(1, 3))),
                "page_start": rnd.randint(1, 6),
                "toc_level": rnd.randint(1, 3),
            }
            for _ in range(rnd.randint(1, 12))
        ]
        page_count = rnd.choice([None, 6, 10])
        assert chapters_mod.normalize_chapter_list(raw, page_count) == _reference_normalize(raw, page_count), raw


def test_chapter_dedup_is_linear():
    """2 000 titres distincts : 20 s avant (comparaisons deux à deux, titres
    renettoyés à chaque fois), sous le verrou PDFium pendant l'import."""
    rnd = random.Random(1)
    letters = "abcdefghijklmnopqrstuvwxyz"
    raw = [
        {
            "title": "Heading " + "".join(rnd.choice(letters) for _ in range(10)),
            "page_start": index + 2,
            "toc_level": 1,
        }
        for index in range(4000)
    ]
    assert _elapsed(chapters_mod.normalize_chapter_list, raw, 4001) < 4.0


def _pdf_with_bookmarks(path, titles):
    from reportlab.pdfgen import canvas

    pdf = canvas.Canvas(str(path))
    for index, title in enumerate(titles, start=1):
        pdf.drawString(72, 720, f"Corps de la page {index}")
        pdf.bookmarkPage(f"p{index}")
        pdf.addOutlineEntry(title, f"p{index}", level=0)
        pdf.showPage()
    pdf.save()
    return str(path)


def test_native_toc_is_read_again(tmp_path):
    """pypdfium2 5 rend des `PdfBookmark` : lus avec l'API de la version 4, AUCUN
    sommaire natif n'était plus lu depuis la mise à jour du 2026-10-12."""
    from pdf_viewer.chapter_index import build_chapter_index
    from pdf_viewer.pdf_document import PdfDocument

    path = _pdf_with_bookmarks(tmp_path / "sommaire.pdf", ["Chapitre 1 Les suites", "Chapitre 2 Les séries", "Annexe"])
    with PdfDocument(path) as pdf:
        assert pdf.toc() == [
            {"level": 1, "title": "Chapitre 1 Les suites", "page": 1},
            {"level": 1, "title": "Chapitre 2 Les séries", "page": 2},
            {"level": 1, "title": "Annexe", "page": 3},
        ]
    assert [c["title"] for c in build_chapter_index(path)] == [
        "Chapitre 1 Les suites",
        "Chapitre 2 Les séries",
        "Annexe",
    ]


def test_native_toc_is_capped(tmp_path, monkeypatch):
    from pdf_viewer.pdf_document import PdfDocument

    path = _pdf_with_bookmarks(tmp_path / "long.pdf", [f"Partie {n} " + "x" * 50 for n in range(1, 7)])
    monkeypatch.setattr(settings, "PDF_TOC_MAX_ENTRIES", 4)
    monkeypatch.setattr(settings, "PDF_TOC_TITLE_MAX_CHARS", 12)
    with PdfDocument(path) as pdf:
        toc = pdf.toc()
    assert len(toc) == 4
    assert all(len(entry["title"]) <= 12 for entry in toc)


def test_chapter_index_releases_the_pdfium_lock(tmp_path, monkeypatch):
    """Le dédoublonnage tournait sous le verrou, et la passe des tailles de
    police tenait tout le document d'un seul tenant."""
    from pdf_viewer import chapter_index
    from pdf_viewer.engine import PDFIUM_LOCK

    from reportlab.pdfgen import canvas

    path = str(tmp_path / "manuel.pdf")
    pdf = canvas.Canvas(path)
    for number in range(1, 8):
        pdf.setFont("Helvetica", 20)
        pdf.drawString(72, 760, f"Chapitre {number}")
        pdf.setFont("Helvetica", 10)
        for line in range(3):
            pdf.drawString(72, 700 - 14 * line, "Un paragraphe de corps de texte assez long pour compter.")
        pdf.showPage()
    pdf.save()
    monkeypatch.setattr(settings, "PDFIUM_BATCH_PAGES", 2)
    lock_free: list[bool] = []

    def probe() -> bool:
        result: list[bool] = []

        def other_thread() -> None:
            got = PDFIUM_LOCK.acquire(timeout=1)
            if got:
                PDFIUM_LOCK.release()
            result.append(got)

        thread = threading.Thread(target=other_thread)
        thread.start()
        thread.join()
        return result[0]

    real_normalize = chapter_index.normalize_chapter_list

    def spy(*args, **kwargs):
        lock_free.append(probe())
        return real_normalize(*args, **kwargs)

    monkeypatch.setattr(chapter_index, "normalize_chapter_list", spy)
    opened: list[int] = []
    real_line_sizes = chapter_index.PdfDocument.line_sizes

    def count_line_sizes(self, page):
        opened.append(page)
        return real_line_sizes(self, page)

    monkeypatch.setattr(chapter_index.PdfDocument, "line_sizes", count_line_sizes)
    chapter_index.build_chapter_index(path)
    assert lock_free and all(lock_free)
    assert opened == list(range(1, 8))


def test_font_size_candidates_are_capped(monkeypatch):
    from pdf_viewer import chapter_index

    monkeypatch.setattr(settings, "CHAPTER_MAX_CANDIDATES", 5)
    body = [("Un paragraphe de corps de texte assez long pour compter.", 10.0, p) for p in range(1, 40)]
    headings = [(f"Titre numero {n}", 14.0, n + 1) for n in range(30)]
    seen: list[int] = []
    real = chapter_index.normalize_chapter_list
    monkeypatch.setattr(chapter_index, "normalize_chapter_list", lambda raw, count: seen.append(len(raw)) or real(raw, count))
    chapter_index._chapters_from_lines(body + headings, 40)
    assert seen == [5]


# ── Rendu des pages (pdf_viewer/page_renderer.py) ──────────────────────────


def test_bounded_scale_keeps_ordinary_pages_and_bounds_huge_ones():
    from pdf_viewer.page_renderer import bounded_scale

    assert bounded_scale(595, 842, 2.0) == 2.0  # A4 au zoom d'ouverture
    assert bounded_scale(842, 1191, 6.0) == 6.0  # A3 au zoom maximal du lecteur
    for width, height, zoom in ((14400, 14400, 2.0), (200000, 200000, 0.5), (1e9, 10, 1.0)):
        scale = bounded_scale(width, height, zoom)
        assert scale < zoom
        assert math.ceil(width * scale) * math.ceil(height * scale) <= settings.PDF_RENDER_MAX_PIXELS
    for bogus in ((0, 0), (-5, 10), (float("nan"), 10), (float("inf"), 10)):
        assert bounded_scale(*bogus, 2.0) == 2.0


def test_a_huge_page_is_rendered_within_the_pixel_budget(tmp_path, monkeypatch):
    """Une page de 14 400 points au zoom 2 demandait 829 Mpx (2,5 Go), alloués
    avant toute vérification ; PDFium accepte aussi 200 000 points (mesuré)."""
    from PIL import Image
    from reportlab.pdfgen import canvas

    from pdf_viewer import page_renderer

    path = str(tmp_path / "geante.pdf")
    pdf = canvas.Canvas(path, pagesize=(14400, 14400))
    pdf.drawString(100, 100, "x")
    pdf.showPage()
    pdf.save()
    monkeypatch.setattr(settings, "PDF_RENDER_MAX_PIXELS", 250_000)
    rendered = page_renderer.render_page(path, 1, 2.0)
    with Image.open(rendered) as image:
        assert image.width * image.height <= 250_000
        assert image.width > 400  # moins fine, jamais refusée
    page_renderer.clear_page_cache(path)


# ── Verrou PDFium (pdf_viewer/engine.py) et documents lents ────────────────


@pytest.fixture
def held_lock():
    """Le verrou moteur tenu par un autre fil, comme par un PDF lent."""
    from pdf_viewer import engine

    started, release = threading.Event(), threading.Event()

    def holder() -> None:
        engine.acquire("/tmp/lent.pdf", None)
        started.set()
        release.wait(10)
        engine.release()

    thread = threading.Thread(target=holder)
    thread.start()
    started.wait(5)
    yield
    release.set()
    thread.join(5)


def test_a_waiter_gives_up_instead_of_waiting_forever(held_lock, monkeypatch):
    from pdf_viewer import engine

    monkeypatch.setattr(settings, "PDFIUM_LOCK_WAIT_S", 0.2)
    start = time.perf_counter()
    with pytest.raises(engine.PdfiumBusy):
        engine.acquire("/tmp/autre.pdf")
    assert time.perf_counter() - start < 2
    assert engine.waiting() == 0


def test_too_many_waiters_are_turned_away_at_once(held_lock, monkeypatch):
    from pdf_viewer import engine

    monkeypatch.setattr(settings, "PDFIUM_MAX_WAITERS", 0)
    start = time.perf_counter()
    with pytest.raises(engine.PdfiumBusy):
        engine.acquire("/tmp/autre.pdf", 5)
    assert time.perf_counter() - start < 0.5


def test_reentry_by_the_holding_thread_never_waits():
    from pdf_viewer import engine

    engine.acquire("/tmp/a.pdf", 0)
    try:
        engine.acquire("/tmp/a.pdf", 0)  # le rendu demandé au milieu d'un index
        engine.release()
    finally:
        engine.release()
    assert engine._holder is None


def test_a_long_hold_marks_the_document_slow(tmp_path, make_pdf, monkeypatch):
    from pdf_viewer import engine, slow_marks

    path = make_pdf(tmp_path / "lent.pdf", ["Une page"])
    monkeypatch.setattr(settings, "PDFIUM_SLOW_HOLD_S", 0.05)
    engine.acquire(path, 0)
    time.sleep(0.1)
    engine.release()
    assert slow_marks.is_marked(path)
    with open(path, "ab") as handle:  # le fichier change : la marque ne vaut plus
        handle.write(b"\n%replaced\n")
    assert not slow_marks.is_marked(path)
    slow_marks.clear(path)


def test_the_watchdog_marks_a_hold_that_never_ends(tmp_path, make_pdf, monkeypatch):
    """L'élève quitte de force pendant un rendu sans fin : la marque doit déjà
    être sur le disque, sinon la vignette repart au lancement suivant."""
    from pdf_viewer import engine, slow_marks

    path = make_pdf(tmp_path / "sans-fin.pdf", ["Une page"])
    monkeypatch.setattr(settings, "PDFIUM_SLOW_HOLD_S", 0.1)
    engine.acquire(path, 0)
    try:
        deadline = time.monotonic() + 5
        while not slow_marks.is_marked(path) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert slow_marks.is_marked(path)
    finally:
        engine.release()
    slow_marks.clear(path)


def test_the_mark_file_is_owner_only(tmp_path, make_pdf):
    import os
    import stat

    from pdf_viewer import slow_marks

    path = make_pdf(tmp_path / "prive.pdf", ["Une page"])
    slow_marks.mark(path)
    mark = slow_marks._mark_file(path)
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(mark).st_mode) == 0o600
    slow_marks.clear(path)
    assert not mark.exists()
