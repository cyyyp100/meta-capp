"""Le moteur PDF occupé ou un document lent, vus de l'API (B5).

Un PDF hostile peut tenir PDFium des dizaines de secondes sur une page, sans
qu'on puisse l'interrompre. L'API ne l'arrête pas ; elle évite d'en rajouter :
la vignette d'un document marqué lent n'est plus rendue d'office, une attente
trop longue du moteur répond 503 (jamais mis en cache), et un import qui
échoue en route ne laisse aucune ligne derrière lui.
"""


def _import(client, tmp_path, make_pdf, name="lent.pdf"):
    path = make_pdf(tmp_path / name, ["Une page de cours"])
    response = client.post("/api/library/import", json={"path": path})
    assert response.status_code == 200, response.text
    return response.json()["id"], path


def test_a_slow_document_keeps_its_reader_but_loses_its_automatic_thumbnail(client, tmp_path, make_pdf):
    from pdf_viewer import page_renderer, slow_marks

    doc_id, path = _import(client, tmp_path, make_pdf)
    page_renderer.clear_page_cache(path)
    slow_marks.mark(path)
    try:
        thumbnail = client.get(f"/api/library/doc/{doc_id}/thumbnail.png")
        assert thumbnail.status_code == 404
        assert thumbnail.headers["cache-control"] == "no-store"
        # Le lecteur, ouvert par l'élève, rend toujours la page — au zoom de
        # la vignette aussi : la règle ne se devine plus du zoom.
        assert client.get(f"/api/library/doc/{doc_id}/page/1.png?zoom=2").status_code == 200
        page_renderer.clear_page_cache(path)
        reader = client.get(f"/api/library/doc/{doc_id}/page/1.png?zoom={page_renderer.THUMBNAIL_ZOOM}")
        assert reader.status_code == 200
    finally:
        slow_marks.clear(path)
        page_renderer.clear_page_cache(path)
    assert client.get(f"/api/library/doc/{doc_id}/thumbnail.png").status_code == 200
    page_renderer.clear_page_cache(path)


def test_a_busy_engine_answers_503_never_cached(client, tmp_path, make_pdf, monkeypatch):
    from pdf_viewer.engine import PdfiumBusy
    from services import library

    doc_id, path = _import(client, tmp_path, make_pdf, "occupe.pdf")

    def busy(*_args, **_kwargs):
        raise PdfiumBusy("verrou PDFium occupé")

    monkeypatch.setattr(library, "_render_page", busy)
    response = client.get(f"/api/library/doc/{doc_id}/page/1.png?zoom=2")
    assert response.status_code == 503
    assert response.json()["code"] == "pdf_busy"
    assert response.headers["retry-after"] == "2"
    assert response.headers["cache-control"] == "no-store"


def test_an_import_that_meets_a_busy_engine_leaves_nothing_behind(client, tmp_path, make_pdf, monkeypatch):
    from pdf_viewer.engine import PdfiumBusy
    from services import orchestrator

    before = client.get("/api/library/documents").json()

    def busy(_path):
        raise PdfiumBusy("verrou PDFium occupé")

    monkeypatch.setattr(orchestrator, "build_chapter_index", busy)
    path = make_pdf(tmp_path / "jamais.pdf", ["Une page"])
    response = client.post("/api/library/import", json={"path": path})
    assert response.status_code == 503
    assert client.get("/api/library/documents").json() == before
