# test_reading_units.py — Les unités de lecture d'une page (lot G, G1).
#
# Un paragraphe, à défaut un tiers de page : titre et étiquette rattachés à ce
# qui suit, liste gardée entière, en-tête courant écarté, deux colonnes lues
# l'une après l'autre, petites unités fusionnées, plafond par page. Sur des
# boîtes et des PDF fabriqués — jamais sur doc_test/ (son banc est dans
# architecture/bancs/39-unites-de-lecture/).
from config import settings
from pdf_viewer.units import segment_units

LINE = 14.0


def _line(y: float, text: str, x: float = 72.0, size: float = 10.0, char_w: float = 5.0):
    """Les mots d'une ligne, en boîtes (x0, y0, x1, y1, mot)."""
    words, cursor = [], x
    for word in text.split():
        width = char_w * len(word)
        words.append((cursor, y, cursor + width, y + size, word))
        cursor += width + char_w
    return words


PROSE = "La photosynthese transforme la lumiere en energie chimique dans les cellules vegetales vertes"


def test_paragraphs_headings_and_lists_become_coherent_units():
    words = []
    y = 40.0
    words += _line(y, "CHAPITRE 2. LA CELLULE 3")  # en-tête courant
    y = 90.0
    words += _line(y, "2.1 Les chloroplastes", size=14.0)
    y += 22
    for _ in range(4):
        words += _line(y, PROSE)
        y += LINE
    y += 10
    words += _line(y, "Fonctions:")
    y += LINE
    for item in ("capter la lumiere du soleil pour la plante", "fabriquer du glucose a partir de gaz", "liberer de l oxygene dans l air"):
        words += _line(y, "• " + item + " " + PROSE[:40], x=84.0)
        y += LINE
    y += 12
    words += _line(y, "2.2 Les mitochondries", size=14.0)
    y += 22
    for _ in range(4):
        words += _line(y, PROSE)
        y += LINE
    units = segment_units(words, 612.0, 792.0)
    texts = [u.text for u in units]
    assert all("CHAPITRE" not in t for t in texts)  # en-tête courant écarté
    assert texts[0].startswith("2.1 Les chloroplastes")  # le titre rejoint ce qui suit
    assert any(t.startswith("Fonctions:") and t.count("•") == 3 for t in texts)  # liste entière
    assert texts[-1].startswith("2.2 Les mitochondries")
    assert [u.rank for u in units] == list(range(1, len(units) + 1))
    assert all(u.y0 < v.y0 for u, v in zip(units, units[1:]))  # ordre de lecture


def test_two_columns_are_read_one_after_the_other():
    words = []
    for column_x in (60.0, 330.0):
        y = 80.0
        for index in range(12):
            if index == 6:
                y += 18  # un blanc : un nouveau paragraphe
            words += _line(y, f"col{int(column_x)} " + PROSE[:38], x=column_x, char_w=4.6)
            y += LINE
    units = segment_units(words, 612.0, 792.0)
    first_right = next(i for i, u in enumerate(units) if u.x0 >= 300)
    assert all(u.x1 < 300 for u in units[:first_right])
    assert all(u.x0 >= 300 for u in units[first_right:])


def test_small_units_merge_and_pages_are_capped():
    words = []
    y = 80.0
    for index in range(20):
        words += _line(y, f"Ligne courte numero {index}.")
        y += LINE + 14  # chaque ligne : un paragraphe à elle seule
    units = segment_units(words, 612.0, 792.0)
    assert 1 <= len(units) <= settings.INTENSIVE_UNITS_PER_PAGE_MAX
    assert sum(len(u.text) for u in units) >= 20 * len("Ligne courte numero 0.")


def test_a_long_block_without_paragraphs_is_cut_in_thirds(monkeypatch):
    monkeypatch.setattr(settings, "INTENSIVE_UNIT_MAX_CHARS", 400)
    words = []
    y = 80.0
    for _ in range(12):
        words += _line(y, PROSE)
        y += LINE
    units = segment_units(words, 612.0, 792.0)
    assert len(units) == 3


def test_a_scan_has_no_unit():
    assert segment_units([], 612.0, 792.0) == []
    assert segment_units([(1, 1, 2, 2, " ")], 612.0, 792.0) == []


def test_a_real_pdf_page_gives_units_with_rects(tmp_path, make_pdf):
    from pdf_viewer.pdf_document import PdfDocument

    text = "\n".join([PROSE] * 5 + [""] * 2 + [PROSE] * 5)
    path = make_pdf(tmp_path / "unites.pdf", [text, ""])
    with PdfDocument(path) as pdf:
        units = pdf.reading_units(1)
        assert pdf.reading_units(2) == []  # page blanche, comme un scan
    assert len(units) >= 1
    for unit in units:
        x0, y0, x1, y1 = unit["rect"]
        assert 0 <= x0 < x1 <= 595 and 0 <= y0 < y1 <= 842
        assert unit["text"]
