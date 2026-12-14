"""Partage local d'une carte (D6) — les six règles.

Sens unique (on exporte des copies), rien sur le réseau, aperçu exact, aucune
donnée cachée (le PNG n'a aucune métadonnée, le PDF n'en a qu'une : Meta-Capp),
écriture dans un seul dossier sans jamais écraser, « Afficher dans le dossier »
seulement pour un fichier que l'appli vient d'écrire, mention « Fait avec
Meta-Capp » partout et mention IA sur ce que Clikoda a écrit.
"""
import re

import pytest

_EXCHANGE = {"question": "Pourquoi le ciel est-il bleu ?", "answer": "La diffusion de Rayleigh : $\\lambda^{-4}$."}


def _png_chunks(data: bytes) -> list[str]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    chunks, index = [], 8
    while index < len(data):
        length = int.from_bytes(data[index:index + 4], "big")
        chunks.append(data[index + 4:index + 8].decode("ascii"))
        index += 12 + length
    return chunks


def test_the_png_carries_no_metadata():
    from services import share

    data, mime, content = share.render("exchange", _EXCHANGE, "png")
    assert mime == "image/png"
    assert _png_chunks(data) == ["IHDR", "IDAT", "IEND"]
    assert "Fait avec Meta-Capp" in content["footer"] and "IA" in content["footer"]


def test_the_pdf_has_one_metadata_meta_capp_and_reads_back(tmp_path):
    import pypdfium2 as pdfium

    from services import share

    data, mime, _content = share.render("exchange", _EXCHANGE, "pdf")
    assert mime == "application/pdf"
    info = dict(re.findall(rb"/(Title|Author|Subject|Keywords|Creator|Producer|CreationDate|ModDate)\s*\(([^)]*)\)", data))
    assert info == {b"Creator": b"Meta-Capp"}
    assert b"Pillow" not in data and b"PIL" not in data
    path = tmp_path / "carte.pdf"
    path.write_bytes(data)
    pdf = pdfium.PdfDocument(str(path))
    try:
        assert len(pdf) == 1
        assert {k: v for k, v in pdf.get_metadata_dict().items() if v} == {"Creator": "Meta-Capp"}
        bitmap = pdf[0].render(scale=0.2)
        assert bitmap.width > 0 and bitmap.height > 0
        bitmap.close()
    finally:
        pdf.close()


def test_saving_never_overwrites_and_names_say_nothing_of_the_card(tmp_path):
    from services import share

    first = share.save("exchange", _EXCHANGE, "png", folder=tmp_path)
    original = (tmp_path / first["name"]).read_bytes()
    second = share.save("exchange", {**_EXCHANGE, "answer": "Autre."}, "png", folder=tmp_path)
    assert first["name"] == "un-echange-avec-clikoda.png"
    assert second["name"] == "un-echange-avec-clikoda-2.png"
    assert (tmp_path / first["name"]).read_bytes() == original  # jamais écrasé
    assert "path" not in first
    assert {p.name for p in tmp_path.iterdir()} == {first["name"], second["name"]}


def test_reveal_shows_only_a_file_this_process_wrote(tmp_path, monkeypatch):
    import subprocess

    from services import share

    opened: list = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: opened.append(args))
    saved = share.save("exchange", _EXCHANGE, "pdf", folder=tmp_path)
    with pytest.raises(share.ShareError):
        share.reveal("pas-un-jeton-connu")
    assert opened == []
    share.reveal(saved["token"])
    # macOS et Windows sélectionnent le fichier ; xdg-open (Linux) ne sait
    # qu'ouvrir son dossier.
    import sys

    shown = tmp_path if sys.platform.startswith("linux") else tmp_path / saved["name"]
    assert len(opened) == 1 and str(shown) in " ".join(map(str, opened[0]))


@pytest.mark.parametrize("source, ai", [("manual", False), ("selection", False), ("auto", True),
                                        ("selection_ai", True), ("exchange", True)])
def test_a_flashcard_carries_the_ai_mention_by_its_source(client, source, ai):
    from db.flashcards import save_flashcard
    from services import share

    card = save_flashcard(1, None, f"Recto {source}", "Verso", source=source)
    content = share.card_content("flashcard", {"card_id": card})
    assert ("IA" in content["footer"]) is ai
    assert content["blocks"][0][1] == f"Recto {source}"  # la carte de la base, pas un texte envoyé


def test_the_api_bounds_what_it_draws(client):
    ok = client.post("/api/share/render", json={"kind": "exchange", "payload": _EXCHANGE})
    assert ok.status_code == 200
    assert ok.json()["data_uri"].startswith("data:image/png;base64,")
    assert "Généré avec l'aide d'une IA" in ok.json()["text"]
    assert client.post("/api/share/render", json={"kind": "exam_sheet", "payload": _EXCHANGE}).status_code == 400
    assert client.post("/api/share/render", json={"kind": "exchange", "payload": {"path": "/etc/passwd"}}).status_code == 422
    huge = {"kind": "exchange", "payload": {"question": "x" * 9000}}
    assert client.post("/api/share/render", json=huge).status_code == 422
    assert client.post("/api/share/render", json={"kind": "flashcard", "payload": {"card_id": 999999}}).status_code == 404
    assert client.post("/api/share/render", json={"kind": "exchange", "payload": {}}).status_code == 400
    assert client.post("/api/share/reveal", json={"token": "inconnu-inconnu"}).status_code == 404
