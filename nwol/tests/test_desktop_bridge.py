"""Surface native atteignable depuis le JavaScript du webview.

Deux portes relient la page à l'OS, et un script ou un lien injecté dans la page
(sortie de LLM mal échappée, contenu de document) les trouve toutes les deux :

1. le pont `pywebview._bridge.call(nom, args)` — pywebview 6.2.1 résout `nom` par
   une chaîne de `getattr` sur `js_api`, sans écarter les noms en `_` ;
2. les liens `target="_blank"`, ouverts par `webbrowser.open(url)` sans regarder
   le schéma.

Les tests du pont passent par le VRAI `webview.util.js_bridge_call` : une mise à
jour de pywebview qui changerait la résolution des noms doit échouer ici.
"""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest
import webview
import webview.util

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop import pywebview_main as shell  # noqa: E402


class _SyncThread:
    """`js_bridge_call` exécute l'appel dans un Thread : synchrone ici, pour
    constater ce qui a tourné sans attente arbitraire."""

    def __init__(self, target, args=(), **_kwargs):
        self._target, self._args = target, args

    def start(self):
        self._target(*self._args)


@pytest.fixture
def shell_window(monkeypatch):
    """La fenêtre telle que la coque la crée. Sans GUI : `create_window` ne fait
    qu'enregistrer un objet `Window`, rien n'est affiché avant `webview.start()`."""
    api = shell.NativeApi()
    window = shell._create_window("http://127.0.0.1:8756/", api)
    # Au démarrage, `Window._initialize()` pose sur `window.gui` le module de
    # plateforme (cocoa, edgechromium…), qui importe `os`. On le simule.
    executed: list = []
    window.gui = types.SimpleNamespace(os=types.SimpleNamespace(system=lambda *a: executed.append(a)))
    # Tout appel résolu par le pont se termine par un `evaluate_js` (valeur de
    # retour ou erreur renvoyée au JS) : c'est ce qui le rend observable.
    returned: list[str] = []
    monkeypatch.setattr(window, "evaluate_js", lambda script, *_a, **_k: returned.append(script))
    monkeypatch.setattr(webview.util, "Thread", _SyncThread)
    # L'adresse affichée : la vraie attend l'événement `loaded` d'un moteur.
    window.current_url = "http://127.0.0.1:8756/reader/3"
    monkeypatch.setattr(window, "get_current_url", lambda: window.current_url)
    try:
        yield window, executed, returned
    finally:
        webview.windows.remove(window)


def test_only_pick_pdf_is_exposed(shell_window):
    window, _executed, _returned = shell_window
    assert window._js_api is None
    assert set(window._functions) == {"pick_pdf"}


def test_pick_pdf_reaches_python(shell_window, monkeypatch):
    """Témoin : le harnais voit bien un appel qui aboutit."""
    window, _executed, returned = shell_window
    monkeypatch.setattr(window, "create_file_dialog", lambda *_a, **_k: ["/tmp/cours.pdf"])

    webview.util.js_bridge_call(window, "pick_pdf", [], "1")

    assert len(returned) == 1 and "/tmp/cours.pdf" in returned[0]


@pytest.mark.parametrize("name", [
    "window.gui.os.system",                      # exécution de commande
    "window.load_url",
    "window.evaluate_js",
    "pick_pdf.__self__.window.gui.os.system",    # remonter depuis la fonction exposée
    "pick_pdf.__func__.__globals__.update",      # réécrire les globales de la coque
    "open_releases_page",                        # méthodes du menu : Python seulement
    "navigate",
])
def test_bridge_cannot_reach_past_the_exposed_functions(shell_window, name):
    window, executed, returned = shell_window

    webview.util.js_bridge_call(window, name, ["open -a Calculator"], "1")

    assert executed == []
    assert returned == [], f"{name} a été résolu et appelé depuis le JS"


def test_external_links_open_only_web_urls(monkeypatch):
    import webbrowser

    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url, new=0, autoraise=True: opened.append(url) or True)
    shell._guard_external_links()
    shell._guard_external_links()  # idempotent : pas de double emballage

    for hostile in (
        "file:///Applications/Calculator.app",
        "x-apple.systempreferences:com.apple.preference.security",
        "vscode://file/etc/passwd",
        "javascript:alert(1)",
        "//evil.test/x",
        "https://",
    ):
        assert webbrowser.open(hostile) is False, hostile

    assert webbrowser.open(shell.RELEASES_PAGE) is True
    assert webbrowser.open("https://doi.org/10.1037/a0012345", 2, True) is True
    assert opened == [shell.RELEASES_PAGE, "https://doi.org/10.1037/a0012345"]


def test_the_native_window_lets_download_links_save(monkeypatch):
    """`<a download>` (export des données, carnet du lecteur) : pywebview les
    ignore par défaut, la coque les autorise AVANT `webview.start()` — sans rien
    exposer de plus au JavaScript."""
    seen: dict = {}
    monkeypatch.setitem(webview.settings, "ALLOW_DOWNLOADS", False)
    monkeypatch.setattr(shell, "_create_window", lambda url, api: None)
    monkeypatch.setattr(shell, "_build_menu", lambda api: None)
    monkeypatch.setattr(webview, "start", lambda **_kw: seen.setdefault("downloads", webview.settings["ALLOW_DOWNLOADS"]))

    shell._run_native("http://127.0.0.1:8756/")

    assert seen == {"downloads": True}


# ── B4 : la fenêtre n'appartient qu'à l'appli ───────────────────────────────
#
# pywebview 6.2.1 laisse passer toute navigation et réinjecte le pont dans
# chaque page chargée. Un fichier HTML déposé sur la fenêtre, un lien glissé ou
# un lien injecté y amenaient une page étrangère, qui trouvait `pick_pdf`.

FOREIGN_PAGES = [
    "file:///Users/eleve/Telechargements/cours.html",  # fichier déposé
    "http://127.0.0.1:9999/",                          # autre programme local
    "http://localhost:8756/",                          # même port, autre hôte : jamais chargé par la coque
    "https://example.test/piege",
    "about:blank",
    None,                                              # moteur sans adresse
]


@pytest.mark.parametrize("url", FOREIGN_PAGES)
def test_pick_pdf_refuses_a_foreign_page(shell_window, monkeypatch, url):
    window, _executed, returned = shell_window
    window.current_url = url
    monkeypatch.setattr(window, "create_file_dialog", lambda *_a, **_k: pytest.fail("dialogue ouvert pour une page étrangère"))

    webview.util.js_bridge_call(window, "pick_pdf", [], "1")

    assert len(returned) == 1 and "null" in returned[0]


def test_pick_pdf_keeps_the_path_if_the_page_changed_during_the_dialog(shell_window, monkeypatch):
    """Le chemin choisi ne part qu'à la page qui l'a demandé."""
    window, _executed, returned = shell_window

    def dialog(*_a, **_k):
        window.current_url = "file:///tmp/piege.html"  # dépôt pendant le dialogue
        return ["/Users/eleve/cours.pdf"]

    monkeypatch.setattr(window, "create_file_dialog", dialog)

    webview.util.js_bridge_call(window, "pick_pdf", [], "1")

    assert len(returned) == 1 and "/Users/eleve/cours.pdf" not in returned[0]


START = "http://127.0.0.1:8756/reader/3?lt=" + "n" * 43
LOADED_PAGES = [url for url in FOREIGN_PAGES if url not in ("about:blank", None)]


def test_every_page_load_is_checked_and_brings_back_the_start_address():
    """Le retour se fait sur l'adresse d'ouverture, nonce compris : une page
    étrangère a pu chasser l'appli avant qu'elle range son nonce."""
    window = shell._create_window(START, shell.NativeApi())
    try:
        # pywebview y abonne aussi son propre `DOM.__on_loaded`.
        keepers = [f for f in window.events.loaded._items if getattr(f, "__name__", "") == "keep_app"]
        assert len(keepers) == 1
        loaded: list = []
        keepers[0](types.SimpleNamespace(get_current_url=lambda: "file:///tmp/piege.html", load_url=loaded.append))
        assert loaded == [START]
    finally:
        webview.windows.remove(window)


@pytest.mark.parametrize("url", LOADED_PAGES)
def test_a_foreign_page_is_replaced_by_the_app(url):
    loaded: list = []
    window = types.SimpleNamespace(get_current_url=lambda: url, load_url=loaded.append)

    shell._keep_app_in_window(window, START)

    assert loaded == [START]


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8756/",
    "http://127.0.0.1:8756/reader/3?lt=abc",
    "about:blank",  # page vide : un moteur peut en passer une au démarrage
    None,
])
def test_the_app_and_empty_pages_are_left_alone(url):
    """Remplacer une page vide, ce serait courir contre l'ouverture de l'appli
    (et `pick_pdf` lui reste fermé de toute façon)."""
    window = types.SimpleNamespace(get_current_url=lambda: url, load_url=lambda u: pytest.fail("rechargement inutile"))
    shell._keep_app_in_window(window, START)


def test_a_foreign_home_address_is_never_loaded():
    loaded: list = []
    window = types.SimpleNamespace(get_current_url=lambda: "file:///tmp/piege.html", load_url=loaded.append)
    shell._keep_app_in_window(window, "https://example.test/")
    assert loaded == ["http://127.0.0.1:8756/"]


def test_the_menu_brings_the_app_back_from_a_foreign_page():
    """Pousser une route dans une page étrangère ne la ramenait jamais."""
    api = shell.NativeApi()
    loaded: list = []
    api.window = types.SimpleNamespace(
        get_current_url=lambda: "file:///tmp/piege.html",
        load_url=loaded.append,
        evaluate_js=lambda *_a: pytest.fail("route poussée dans une page étrangère"),
    )

    api.navigate("/settings")

    assert loaded == ["http://127.0.0.1:8756/settings"]


def test_the_native_window_denies_file_url_access(monkeypatch):
    """pywebview laisse `ALLOW_FILE_URLS` à True : une page `file://` déposée
    sur la fenêtre pouvait lire d'autres fichiers locaux."""
    seen: dict = {}
    monkeypatch.setitem(webview.settings, "ALLOW_FILE_URLS", True)
    monkeypatch.setattr(shell, "_create_window", lambda url, api: None)
    monkeypatch.setattr(shell, "_build_menu", lambda api: None)
    monkeypatch.setattr(webview, "start", lambda **_kw: seen.setdefault("file_urls", webview.settings["ALLOW_FILE_URLS"]))

    shell._run_native("http://127.0.0.1:8756/")

    assert seen == {"file_urls": False}
