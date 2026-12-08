"""Centres d'intérêt de l'accueil d'une langue (B9).

Saisis par l'élève, ils partent au modèle (bible du feuilleton) : bornés côté
serveur, en nombre et en longueur, et sans doublon — la casse et les accents ne
font pas deux centres d'intérêt.
"""
from config import settings


def test_interests_are_cut_deduplicated_and_capped():
    from services.lang_runs import clean_interests

    raw = ["Échecs", "echecs", "  ÉCHECS ", "Jeux   vidéo", "x" * 100, 3, ""] + [f"thème {i}" for i in range(20)]
    kept = clean_interests(raw)
    assert kept[:3] == ["Échecs", "Jeux vidéo", "x" * settings.LANG_INTEREST_MAX_CHARS]
    assert len(kept) == settings.LANG_INTERESTS_MAX
    assert clean_interests(None) == []


def test_the_request_is_bounded(client):
    too_many = {"interests": ["a"] * (settings.LANG_INTERESTS_REQUEST_MAX + 1), "has_studied": False}
    too_long = {"interests": ["a" * (settings.LANG_INTEREST_REQUEST_MAX_CHARS + 1)], "has_studied": False}
    for body in (too_many, too_long):
        assert client.post("/api/lang/espagnol/onboarding", json=body).status_code == 422


def test_more_than_twelve_ticked_interests_no_longer_fail(client, monkeypatch):
    """Dix centres proposés et trois libres : la requête en portait treize, au-delà
    de l'ancienne limite (12), et l'accueil échouait. Le service en garde huit."""
    from services import lang_runs

    seen: list = []
    monkeypatch.setattr(lang_runs, "onboarding", lambda language, interests, has_studied: seen.append(interests) or {"ok": True, "next": "zero"})
    body = {"interests": [f"centre {i}" for i in range(13)], "has_studied": False}
    assert client.post("/api/lang/espagnol/onboarding", json=body).status_code == 200
    assert len(seen[0]) == 13  # la route transmet ; le service coupe (test précédent)
