# test_page_image_policy.py — L'image de la page ne part au modèle que si elle sert (B6).
#
# Une page de texte bien extrait part sans son image : la réponse arrive plus
# vite, sans les ~270 tokens de la vision. L'image reste jointe pour une page
# avec peu de texte (scan), une figure (images, tracés) ou des formules. Et
# aucune consigne ne parle d'une image qui n'est pas jointe : un petit modèle
# en inventerait le contenu.
import dataclasses

import pytest

from config import settings

_PROSE = (
    "La photosynthese transforme l'energie lumineuse en energie chimique. "
    "Les chloroplastes captent la lumiere et produisent du glucose a partir "
    "du dioxyde de carbone et de l'eau, en liberant de l'oxygene dans l'air."
)


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    import db
    from db import close_connection
    from services import library

    close_connection()
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "nwol.db"))
    monkeypatch.setattr(library, "_PAGE_TEXT_CACHE", type(library._PAGE_TEXT_CACHE)())
    monkeypatch.setattr(library, "_PAGE_VISUALS_CACHE", type(library._PAGE_VISUALS_CACHE)())
    from db.schema import initialize_schema

    initialize_schema()
    yield
    close_connection()


def _doc(path, draw) -> int:
    """Un PDF d'une page dessinée par `draw(canvas)`, importé en base."""
    from reportlab.pdfgen import canvas

    from db.documents import upsert_document

    pdf = canvas.Canvas(str(path))
    draw(pdf)
    pdf.showPage()
    pdf.save()
    return upsert_document(str(path), path.name, 1, "pdfium_scroll", False)


def _prose(pdf, font="Helvetica", lines=4):
    pdf.setFont(font, 11)
    for index in range(lines):
        pdf.drawString(60, 760 - 16 * index, _PROSE[:95])
        pdf.drawString(60, 744 - 16 * index, _PROSE[95:])


def test_a_page_of_plain_text_goes_without_its_image(fresh_db, tmp_path):
    from services.assistant import page_needs_image

    doc_id = _doc(tmp_path / "texte.pdf", _prose)
    assert page_needs_image(doc_id, 1) is False


def test_a_page_with_little_text_keeps_its_image(fresh_db, tmp_path):
    from services.assistant import page_needs_image

    doc_id = _doc(tmp_path / "scan.pdf", lambda pdf: pdf.drawString(60, 760, "Figure 3"))
    assert page_needs_image(doc_id, 1) is True


def test_a_page_with_a_picture_keeps_its_image(fresh_db, tmp_path):
    from PIL import Image

    from services.assistant import page_needs_image

    picture = tmp_path / "schema.png"
    Image.new("RGB", (200, 150), "steelblue").save(picture)

    def draw(pdf):
        _prose(pdf, lines=3)
        pdf.drawImage(str(picture), 60, 300, width=300, height=220)

    doc_id = _doc(tmp_path / "figure.pdf", draw)
    assert page_needs_image(doc_id, 1) is True


def test_a_drawn_figure_keeps_its_image(fresh_db, tmp_path):
    from services.assistant import page_needs_image

    def draw(pdf):
        _prose(pdf, lines=3)
        for index in range(settings.PAGE_IMAGE_MIN_PATHS):
            pdf.line(60, 200 + 5 * index, 400, 210 + 5 * index)

    doc_id = _doc(tmp_path / "courbe.pdf", draw)
    assert page_needs_image(doc_id, 1) is True


def _pdf_with_fonts(path, runs) -> str:
    """Un PDF écrit à la main : `runs` = [(nom de police, texte)], une ligne
    chacun. reportlab ne sait pas nommer une police /CMSY10 (sa « Symbol »
    ressort en ZapfDingbats chez PDFium) ; une police non embarquée suffit,
    PDFium en garde le nom de base."""
    fonts = sorted({name for name, _text in runs})
    font_ref = {name: f"F{index}" for index, name in enumerate(fonts, start=1)}
    content = "".join(
        f"BT /{font_ref[name]} 11 Tf 60 {760 - 16 * line} Td ({text}) Tj ET\n"
        for line, (name, text) in enumerate(runs)
    ).encode("latin-1")
    font_objects = {name: 5 + index for index, name in enumerate(fonts)}
    resources = " ".join(f"/{font_ref[name]} {font_objects[name]} 0 R" for name in fonts)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        f"/Resources << /Font << {resources} >> >> >>".encode(),
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
    ] + [f"<< /Type /Font /Subtype /Type1 /BaseFont /{name} >>".encode() for name in fonts]
    data = b"%PDF-1.7\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(data))
        data += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(data)
    data += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    data += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    data += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    path.write_bytes(data)
    return str(path)


def test_formulas_keep_the_image(fresh_db, tmp_path):
    from db.documents import upsert_document
    from services.assistant import page_needs_image

    prose = [("Helvetica", _PROSE[:95]), ("Helvetica", _PROSE[95:])] * 3
    plain = _pdf_with_fonts(tmp_path / "prose.pdf", prose)
    maths = _pdf_with_fonts(tmp_path / "formules.pdf", prose + [("CMSY10", "abc")] * 4)
    assert page_needs_image(upsert_document(plain, "prose.pdf", 1, "pdfium_scroll", False), 1) is False
    assert page_needs_image(upsert_document(maths, "formules.pdf", 1, "pdfium_scroll", False), 1) is True
    unicode_math = "Soit f : x → x² et ∀ε > 0, ∃δ, |x − a| ≤ δ ⇒ |f(x) − f(a)| ≤ ε. " * 4
    from services import assistant

    assert assistant._math_char_ratio(unicode_math) >= settings.PAGE_IMAGE_MATH_CHAR_RATIO
    assert assistant._math_char_ratio(_PROSE) == 0.0


def test_a_page_with_too_many_objects_counts_as_a_figure(fresh_db, tmp_path, monkeypatch):
    """Les objets d'une page viennent de son auteur : le parcours s'arrête au
    plafond, et la page garde alors son image."""
    from services.assistant import page_needs_image

    doc_id = _doc(tmp_path / "dense.pdf", _prose)
    monkeypatch.setattr(settings, "PAGE_OBJECTS_MAX", 2)
    assert page_needs_image(doc_id, 1) is True


def test_the_assistant_attaches_the_image_only_where_it_helps(fresh_db, tmp_path, monkeypatch):
    from services import assistant, llm_models

    profile = llm_models.active_profile()
    monkeypatch.setattr(llm_models, "active_profile", lambda: dataclasses.replace(profile, supports_images=True))
    text_id = _doc(tmp_path / "texte.pdf", _prose)
    scan_id = _doc(tmp_path / "scan.pdf", lambda pdf: pdf.drawString(60, 760, "Figure 3"))
    assert assistant._page_image_paths(text_id, 1) == []
    assert len(assistant._page_image_paths(scan_id, 1)) == 1


@pytest.mark.parametrize("attached, mentioned", [(True, True), (False, False), (None, True)])
def test_prompts_mention_the_image_only_when_it_is_attached(monkeypatch, attached, mentioned):
    from llm import prompts
    from services import llm_models

    profile = llm_models.active_profile()
    monkeypatch.setattr(llm_models, "active_profile", lambda: dataclasses.replace(profile, supports_images=True))
    builders = (
        lambda: prompts.build_question_prompt(paragraph=_PROSE),
        lambda: prompts.build_rephrasing_prompt(paragraph=_PROSE, attempt_count=1),
        lambda: prompts.build_assistant_answer_prompt(page_text=_PROSE, user_question="Pourquoi ?"),
        lambda: prompts.build_evaluation_prompt(
            question={"question": "Que produit la photosynthese ?", "type": "open"},
            user_answer="du glucose",
            paragraph=_PROSE,
        ),
    )
    for build in builders:
        if attached is None:
            text = build()
        else:
            with prompts.page_image_attached(attached):
                text = build()
        assert (("image" in text.lower()) is mentioned), text[:300]


def test_the_client_builds_the_prompt_for_the_image_it_sends(monkeypatch):
    from llm import ollama_client
    from services import llm_models

    profile = llm_models.active_profile()
    monkeypatch.setattr(llm_models, "active_profile", lambda: dataclasses.replace(profile, supports_images=True))
    sent: list = []
    monkeypatch.setattr(
        ollama_client,
        "_run_json_async",
        lambda label, prompt, parser, ok, err, model, image_paths=None: sent.append((prompt, image_paths)),
    )
    ollama_client.generate_rephrasing_async({"paragraph": _PROSE, "attempt_count": 1, "image_paths": []}, None, None)
    ollama_client.generate_rephrasing_async(
        {"paragraph": _PROSE, "attempt_count": 1, "image_paths": ["/tmp/page.png"]}, None, None
    )
    (without, no_images), (with_image, images) = sent
    assert "image" not in without.lower() and no_images == []
    assert "image" in with_image.lower() and images == ["/tmp/page.png"]


def test_a_font_name_too_long_is_ignored(tmp_path, monkeypatch):
    """Relecture de B6–B9 : la taille du nom de police vient de l'auteur du PDF ;
    sa borne est un réglage nommé, et au-delà le nom est ignoré. (PDFium tronque
    déjà un nom PDF trop long : la borne s'éprouve en l'abaissant.)"""
    from pdf_viewer.pdf_document import PdfDocument

    path = _pdf_with_fonts(tmp_path / "police.pdf", [("CMSY10", "abc")] * 4)
    with PdfDocument(path) as doc:
        assert doc.page_visuals(1)["math_font_objects"] == 4
    monkeypatch.setattr(settings, "PDF_FONT_NAME_MAX_BYTES", 4)
    with PdfDocument(path) as doc:
        assert doc.page_visuals(1)["math_font_objects"] == 0
