#!/usr/bin/env python3
# desktop/pywebview_main.py — Coque desktop native (pywebview).
#
# Lance le serveur FastAPI local dans un thread démon, attend qu'il réponde,
# puis ouvre une FENÊTRE NATIVE pointant dessus. C'est le mode "logiciel" :
# aucun navigateur, aucune URL visible pour l'utilisateur. Le frontend compilé
# (frontend/dist) est servi par FastAPI lui-même (même origine).
#
# Sans fenêtre native possible (Linux sans GTK ni Qt, session sans affichage,
# Windows sans WebView2…), la MÊME application s'ouvre dans le navigateur par
# défaut : seule la coque change, le serveur et ses gardes sont identiques.
#
# Usage :  python desktop/pywebview_main.py
#          python desktop/pywebview_main.py --browser       # navigateur par défaut
#          python desktop/pywebview_main.py --server-only   # smoke test headless
from __future__ import annotations

import argparse
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "nwol"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import uvicorn  # noqa: E402
import webview  # noqa: E402
from webview.menu import Menu, MenuAction, MenuSeparator  # noqa: E402

from i18n import t  # noqa: E402
from server import security  # noqa: E402
from server.app import create_app  # noqa: E402
from server.config import FRONTEND_DIST, HOST, PORT  # noqa: E402
from config.settings import BROWSER_AUTO_STOP_S, DB_PATH  # noqa: E402
from services import lifecycle  # noqa: E402
from services.secrets_store import register_secret  # noqa: E402
from services.updates import RELEASES_PAGE  # noqa: E402

logger = logging.getLogger("desktop")


class NativeApi:
    """Actions natives de la coque : sélecteur de fichier et ponts du menu.

    UNE seule de ces méthodes est joignable depuis le JavaScript : `pick_pdf`,
    publiée par `_create_window`. L'objet n'est jamais passé en `js_api` — voir
    `_create_window` pour la raison. Les autres méthodes ne sont appelées que
    par la barre de menu, côté Python."""

    def __init__(self) -> None:
        self.window = None

    def pick_pdf(self) -> str | None:
        """Ouvre le dialogue fichier natif et renvoie le chemin choisi.

        Accepte les PDF ET les fichiers de code/texte (le backend valide
        réellement le format et refuse les binaires).

        Seule une page de l'appli y a droit (B4) : pywebview réinjecte le pont
        dans TOUTE page qui se charge dans la fenêtre (fichier HTML déposé,
        lien glissé). Une page étrangère ouvrirait le dialogue sans contexte,
        autant de fois qu'elle veut, et lirait le chemin choisi — nom du compte
        et arborescence compris. L'adresse est revérifiée APRÈS le dialogue :
        le chemin ne part qu'à la page qui l'a demandé."""
        if self.window is None or not self._showing_app():
            logger.warning("Sélecteur de fichier refusé : la fenêtre n'affiche pas l'application.")
            return None
        code_glob = (
            "*.py;*.pyw;*.js;*.mjs;*.cjs;*.jsx;*.ts;*.tsx;*.java;*.kt;*.scala;*.c;*.h;"
            "*.cpp;*.cc;*.hpp;*.cs;*.go;*.rs;*.swift;*.rb;*.php;*.pl;*.lua;*.dart;*.sh;"
            "*.bash;*.zsh;*.ps1;*.sql;*.r;*.jl;*.m;*.html;*.htm;*.xml;*.css;*.scss;*.less;"
            "*.vue;*.svelte;*.json;*.yaml;*.yml;*.toml;*.ini;*.cfg;*.md;*.markdown;*.txt;"
            "*.log;*.tf;*.proto;*.gradle;*.clj;*.ex;*.exs;*.hs;*.ml"
        )
        result = self.window.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=False,
            file_types=(
                f"{t('desktop.files_readable')} (*.pdf;{code_glob})",
                "PDF (*.pdf)",
                f"{t('desktop.files_code')} ({code_glob})",
                f"{t('desktop.files_all')} (*.*)",
            ),
        )
        if not result or not self._showing_app():
            return None
        return result[0] if isinstance(result, (list, tuple)) else str(result)

    def _showing_app(self) -> bool:
        try:
            return _is_app_url(self.window.get_current_url())
        except Exception:  # pragma: no cover - dépend de la coque native
            return False

    # ── Ponts menu natif → routes React ─────────────────────────────────────
    #
    # La barre de menu vit côté Python, l'application côté JS : le seul lien
    # entre les deux est `evaluate_js`. On pousse la route dans l'historique du
    # navigateur embarqué puis on notifie React — un `location.href = …`
    # rechargerait tout le bundle à chaque clic de menu.

    def navigate(self, route: str) -> None:
        """Pousse une route côté React. Best-effort : la fenêtre peut être fermée.

        Si la fenêtre montre autre chose que l'appli, pousser une route dans
        cette page ne la ramènerait jamais : on recharge l'appli à la place."""
        if self.window is None:
            return
        if not self._showing_app():
            try:
                self.window.load_url(_app_url(route))
            except Exception:  # pragma: no cover - dépend de la coque native
                logger.debug("Retour à l'application impossible : %s", route, exc_info=True)
            return
        safe = json.dumps(str(route or "/"))
        try:
            self.window.evaluate_js(
                "(function(r){"
                " window.history.pushState({}, '', r);"
                " window.dispatchEvent(new PopStateEvent('popstate'));"
                f"}})({safe});"
            )
        except Exception:  # pragma: no cover - dépend de la coque native
            logger.debug("Navigation menu ignorée : %s", route, exc_info=True)

    def open_document(self) -> None:
        """« Fichier ▸ Ouvrir un document… » : le dialogue natif, puis le lecteur.

        Réutilise `pick_pdf` et le MÊME chemin d'import que la ligne de commande
        (`_open_document`) : le menu n'est qu'un déclencheur, pas une seconde
        implémentation de l'import."""
        path = self.pick_pdf()
        if not path:
            return
        doc_id = _open_document(path)
        self.navigate(f"/reader/{doc_id}" if doc_id else "/")

    def set_theme(self, theme: str) -> None:
        """« Affichage ▸ Thème clair/sombre ».

        Le menu ne pose PAS l'attribut lui-même : il émet un événement que le
        store de thème écoute. Écrire `data-theme` directement laisserait le
        store React sur l'ancienne valeur, et le premier clic sur la bascule de
        la barre latérale reviendrait au thème qu'on vient de quitter."""
        if theme not in ("light", "dark", "system") or self.window is None:
            return
        try:
            self.window.evaluate_js(
                "window.dispatchEvent(new CustomEvent('metacapp:theme',"
                f" {{ detail: {json.dumps(theme)} }}));"
            )
        except Exception:  # pragma: no cover - dépend de la coque native
            logger.debug("Bascule de thème ignorée", exc_info=True)

    def zoom(self, direction: int) -> None:
        """« Affichage ▸ Zoom + / − ». Bornes dures : 70 % à 160 %.

        Sans bornes, quelques clics de trop rendent l'application inutilisable
        et il n'existe aucun raccourci natif pour revenir (`MenuAction` n'a pas
        de raccourci clavier en pywebview 6.2.1)."""
        if self.window is None:
            return
        step = 0.1 if direction > 0 else -0.1
        try:
            self.window.evaluate_js(
                "(function(step){"
                " var root = document.documentElement;"
                " var current = parseFloat(root.style.zoom || '1') || 1;"
                " root.style.zoom = String(Math.min(1.6, Math.max(0.7, current + step)));"
                f"}})({step});"
            )
        except Exception:  # pragma: no cover - dépend de la coque native
            logger.debug("Zoom ignoré", exc_info=True)

    def toggle_fullscreen(self) -> None:
        if self.window is None:
            return
        try:
            self.window.toggle_fullscreen()
        except Exception:  # pragma: no cover - dépend de la coque native
            logger.debug("Plein écran ignoré", exc_info=True)

    def start_tour(self) -> None:
        """« Aide ▸ Tutoriel » : rejoue la visite guidée du premier lancement.

        Deux gestes, dans cet ordre : on ramène l'accueil (la première bulle
        s'ancre sur son bouton d'import), PUIS on émet l'événement. Le menu ne
        remet pas les préférences à zéro lui-même — il le demande au store, qui
        est le seul à savoir ce qu'une visite « recommencée » veut dire
        (`frontend/src/features/tour/useTour.ts`)."""
        if self.window is None:
            return
        self.navigate("/")
        try:
            self.window.evaluate_js(
                "window.dispatchEvent(new CustomEvent('metacapp:tour'));"
            )
        except Exception:  # pragma: no cover - dépend de la coque native
            logger.debug("Relance de la visite ignorée", exc_info=True)

    def open_releases_page(self) -> None:
        """Ouvre la page de téléchargement — l'URL EN DUR, jamais une URL reçue.

        Voir `services/updates.py` : sur macOS, `webbrowser.open()` passe par
        `open(1)`, qui honore `file://` et les schémas d'application. Une URL
        issue d'une réponse réseau y serait une primitive d'exécution locale."""
        import webbrowser

        webbrowser.open(RELEASES_PAGE)


def _build_menu(api: NativeApi) -> list[Menu]:
    """Barre de menu native (pywebview 6.2.1).

    Deux limites assumées, pas contournées :

    - `MenuAction` n'a PAS de raccourci clavier en 6.2.1 (le `# TODO` est dans
      `webview/menu.py`). ⌘O et ⌘, sont donc gérés par un `keydown` global côté
      React (`frontend/src/features/shell/useAppShortcuts.ts`) — un seul endroit
      les déclare, et c'est celui-là.
    - Le menu est construit AVANT tout changement de langue en cours de session :
      ses libellés restent dans la langue du démarrage. Les Réglages le disent
      (`settings.menu_lang_note`) plutôt que de laisser croire à un bug."""
    return [
        Menu(t("menu.file"), [
            MenuAction(t("menu.open_pdf"), api.open_document),
            MenuAction(t("menu.library"), lambda: api.navigate("/")),
            MenuSeparator(),
            MenuAction(t("menu.settings"), lambda: api.navigate("/settings")),
        ]),
        Menu(t("menu.view"), [
            MenuAction(t("menu.zoom_in"), lambda: api.zoom(1)),
            MenuAction(t("menu.zoom_out"), lambda: api.zoom(-1)),
            MenuSeparator(),
            MenuAction(t("menu.theme_light"), lambda: api.set_theme("light")),
            MenuAction(t("menu.theme_dark"), lambda: api.set_theme("dark")),
            MenuSeparator(),
            MenuAction(t("menu.fullscreen"), api.toggle_fullscreen),
        ]),
        Menu(t("menu.help"), [
            MenuAction(t("menu.tutorial"), api.start_tour),
            MenuAction(t("menu.report_issue"), lambda: api.navigate("/settings/help")),
            MenuAction(t("menu.rate"), api.open_releases_page),
            MenuAction(t("menu.check_updates"), lambda: api.navigate("/settings/updates")),
            MenuSeparator(),
            MenuAction(t("menu.about"), lambda: api.navigate("/settings/about")),
        ]),
    ]


def _create_window(start_url: str, api: NativeApi):
    """Fenêtre principale — et la liste EXHAUSTIVE de ce que le JS peut appeler.

    pywebview 6.2.1 résout un appel venu du JavaScript par une chaîne de
    `getattr` sur l'objet `js_api` (`webview/util.py:js_bridge_call`), sans
    écarter les noms en `_` ni vérifier la liste qu'il a lui-même publiée.
    Passer `NativeApi` en `js_api` rendait donc joignable tout ce qu'on atteint
    par attributs depuis lui : `window.gui` est le module de plateforme, qui
    importe `os`, et `pywebview._bridge.call("window.gui.os.system", [...])`
    était une exécution de commande offerte à n'importe quel script injecté dans
    la page. Une fonction passée à `window.expose` est cherchée par nom EXACT
    dans un dict : aucune traversée possible.

    Le frontend n'appelle que `pick_pdf` (`frontend/src/api/platform.ts`). Tout
    ajout ici élargit la surface native atteignable depuis le webview :
    `tests/test_desktop_bridge.py` fige la liste."""
    window = webview.create_window("Meta-Capp", start_url, width=1280, height=860)
    window.expose(api.pick_pdf)
    window.events.loaded += _app_keeper(start_url)
    api.window = window
    return window


def _app_keeper(home: str) -> Callable:
    """Ce que l'événement `loaded` appelle : `_keep_app_in_window` vers `home`.

    `home` est l'adresse d'ouverture, nonce compris : une page étrangère a pu
    chasser l'appli avant qu'elle range son nonce (stockage privé de la
    fenêtre), et revenir sur `/` sans lui la laisserait muette (403 partout)."""

    def keep_app(window) -> None:  # le nom `window` : pywebview le passe ainsi
        _keep_app_in_window(window, home)

    return keep_app


def _keep_app_in_window(window, home: str) -> None:
    """Une page étrangère dans la fenêtre est aussitôt remplacée par l'appli (B4).

    pywebview 6.2.1 laisse passer toute navigation (aucun filtre côté Cocoa ni
    WebView2) : un fichier HTML déposé, un lien glissé ou un lien injecté
    prenaient la fenêtre, et le menu ne savait plus y revenir. L'événement
    `loaded` suit chaque chargement ; il tourne sur son propre fil, d'où l'on
    peut lire l'adresse sans bloquer le fil principal.

    Une page vide (`about:blank`, ou aucune adresse) est laissée : elle n'a
    rien à montrer, `pick_pdf` lui reste fermé, et un moteur peut en passer une
    au démarrage — la remplacer, ce serait courir contre l'ouverture de l'appli."""
    try:
        url = window.get_current_url()
    except Exception:  # pragma: no cover - dépend de la coque native
        return
    if url in (None, "", "about:blank") or _is_app_url(url):
        return
    logger.warning("Page étrangère dans la fenêtre (%.80r) : retour à l'application.", url)
    try:
        window.load_url(home if _is_app_url(home) else _app_url("/"))
    except Exception:  # pragma: no cover - dépend de la coque native
        logger.debug("Retour à l'application impossible", exc_info=True)


_APP_ORIGIN = f"http://{HOST}:{PORT}"


def _app_url(route: str) -> str:
    route = str(route or "/")
    return _APP_ORIGIN + (route if route.startswith("/") else f"/{route}")


def _is_app_url(url: object) -> bool:
    """Vrai pour une adresse de l'appli : `http://127.0.0.1:8756/…`, rien d'autre."""
    if not isinstance(url, str):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "http" and parts.netloc == f"{HOST}:{PORT}"


_WEB_SCHEMES = ("https", "http")


def _is_web_url(url: object) -> bool:
    try:
        parts = urllib.parse.urlsplit(str(url))
    except ValueError:
        return False
    return parts.scheme.lower() in _WEB_SCHEMES and bool(parts.hostname)


def _guard_external_links() -> None:
    """N'ouvre dans le navigateur système QUE des URL web.

    pywebview 6.2.1 ouvre tout lien `target="_blank"` du webview par
    `webbrowser.open(url)` sans regarder le schéma (`platforms/cocoa.py`,
    `platforms/edgechromium.py`). Sur macOS, `webbrowser.open()` passe par
    `open(1)`, qui honore `file://` et les schémas d'application : un lien
    injecté dans la page devenait, au premier clic, l'exécution locale que
    `services/updates.py` s'interdit. Le garde est posé sur `webbrowser.open`
    lui-même, par où passent les deux coques ET `open_releases_page`."""
    import webbrowser

    if getattr(webbrowser.open, "_metacapp_guard", False):
        return
    unguarded = webbrowser.open

    def guarded_open(url, new=0, autoraise=True):
        if not _is_web_url(url):
            logger.warning("Ouverture externe refusée (schéma non web) : %.80r", url)
            return False
        return unguarded(url, new, autoraise)

    guarded_open._metacapp_guard = True
    webbrowser.open = guarded_open


# Appels à NOTRE serveur local : jamais par un proxy. `urlopen` applique celui du
# système (réglages réseau macOS/Windows, variables `http_proxy`) même à
# 127.0.0.1, que les exceptions par défaut n'excluent pas : derrière le proxy
# d'un réseau d'école, la sonde de démarrage échouait (« le serveur local n'a
# pas démarré ») et le nonce partait au proxy avec les sondes d'instance.
_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _claim_port() -> socket.socket | None:
    """Réserve le port du serveur, ou None s'il est déjà tenu.

    Le bind EST le test. Sonder le port puis laisser uvicorn le prendre
    laissait réussir deux lancements simultanés (double-clic impatient) : le
    perdant voyait répondre le serveur du gagnant et ouvrait une fenêtre munie
    d'un nonce que ce serveur ignorait — 403 partout. Le socket réservé est
    confié tel quel à uvicorn (`_serve`)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name != "nt":
        # Comme uvicorn : se relancer aussitôt après une fermeture (TIME_WAIT).
        # Jamais sous Windows, où l'option permet de prendre un port déjà écouté.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((HOST, PORT))
        # Écouter tout de suite : sous Linux, deux sockets SO_REUSEADDR peuvent
        # partager un port tant qu'AUCUN n'écoute — et uvicorn n'écoute
        # qu'après son lifespan (migrations…), soit plusieurs secondes.
        sock.listen()
    except OSError:
        sock.close()
        return None
    return sock


def _serve(holder: dict, sock: socket.socket) -> None:
    # `timeout_graceful_shutdown` : à l'arrêt, uvicorn attend que chaque
    # requête en cours ait répondu, sans limite par défaut — or une requête qui
    # attend Clikoda peut durer des minutes. Quitter en mode navigateur coupe ces
    # générations (services/lifecycle.quit_app) ; ceci borne le reste.
    config = uvicorn.Config(
        create_app(), host=HOST, port=PORT, log_level="warning", timeout_graceful_shutdown=5
    )
    server = uvicorn.Server(config)
    holder["server"] = server
    server.run(sockets=[sock])


def _wait_until_ready(timeout: float = 15.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            _LOCAL.open(f"http://{HOST}:{PORT}/api/health", timeout=0.5)
            return True
        except Exception:
            time.sleep(0.2)
    return False


def _open_document(path: str) -> int | None:
    """Importe un document passé en ligne de commande. Renvoie son id."""
    from services import code_reader
    from services.orchestrator import import_code, import_pdf

    if not code_reader.is_openable(path):
        logger.error("Format non pris en charge : %s", path)
        return None
    try:
        doc = import_pdf(path) if path.lower().endswith(".pdf") else import_code(path)
        return int(doc.get("id")) if doc else None
    except Exception:
        logger.exception("Import impossible : %s", path)
        return None


# Ce qui, modifié, périme `frontend/dist`. `vite.config.ts` et les manifestes en
# font partie : changer un alias ou une dépendance change le bundle sans qu'un
# seul `.tsx` ait bougé.
_FRONTEND_SOURCES = ("src", "index.html", "package.json", "package-lock.json", "vite.config.ts", "tsconfig.json")


def _newest_mtime(path: Path) -> float:
    """Date de la modification la plus récente sous `path` (0.0 s'il n'existe pas)."""
    if not path.exists():
        return 0.0
    if path.is_file():
        return path.stat().st_mtime
    newest = 0.0
    for child in path.rglob("*"):
        try:
            if child.is_file():
                newest = max(newest, child.stat().st_mtime)
        except OSError:
            continue
    return newest


def _build_frontend_if_needed() -> None:
    """Compile le frontend s'il manque — OU s'il date d'avant ses sources.

    La condition ne portait que sur l'ABSENCE du bundle. Un `dist/` présent mais
    périmé était donc servi tel quel : on relançait l'application après avoir
    corrigé un composant et on regardait, sans le savoir, le bundle de la veille
    — puis on cherchait le bug dans la correction. Une compilation incrémentale
    coûte quelques centaines de millisecondes ; ce quiproquo-là coûte une heure.

    En mode gelé, `frontend/` n'est pas embarqué : rien à comparer, rien à faire.
    """
    frontend = ROOT / "frontend"
    if getattr(sys, "frozen", False) or not frontend.is_dir():
        return

    has_dist = FRONTEND_DIST.is_dir()
    if has_dist:
        built = _newest_mtime(FRONTEND_DIST)
        sources = max(_newest_mtime(frontend / name) for name in _FRONTEND_SOURCES)
        if sources <= built:
            return
        logger.info("Frontend périmé — recompilation (npm run build)…")
    else:
        logger.info("Frontend non compilé — build automatique (npm run build)…")

    import subprocess

    try:
        # Chemin COMPLET de npm : sous Windows c'est `npm.cmd`, qu'un nom nu
        # passé à CreateProcess ne trouve pas (FileNotFoundError).
        npm = shutil.which("npm")
        if npm is None:
            raise FileNotFoundError("npm introuvable dans le PATH (Node.js est-il installé ?)")
        subprocess.run([npm, "run", "build"], cwd=str(frontend), check=True)
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        logger.error(
            "Build du frontend impossible (%s). Lance manuellement :\n"
            "    cd frontend && npm install && npm run build",
            exc,
        )
        # Sans bundle du tout il n'y a pas d'application à montrer ; avec un
        # bundle périmé, l'ancien vaut mieux que rien.
        if not has_dist:
            sys.exit(1)


# ── Instance déjà lancée ─────────────────────────────────────────────────────
#
# Le port est fixe (8756). Un second lancement ne pouvait pas l'obtenir, mais
# `_wait_until_ready` voyait répondre le PREMIER serveur et ouvrait une fenêtre
# munie d'un nonce que ce serveur ne connaît pas : 403 partout, application
# morte. En mode navigateur le serveur survit à l'onglet fermé, ce cas devient
# courant. Chaque instance publie donc son nonce dans le dossier de données
# (fichier 0600 : un processus local de l'utilisateur lit de toute façon la base
# directement ; le nonce protège des PAGES WEB, qui n'atteignent pas ce
# fichier, et des AUTRES comptes de la machine, avec qui 127.0.0.1 est
# partagé), et un second lancement rouvre simplement l'instance existante —
# après qu'elle a prouvé connaître ce nonce (`_instance_proves`, B4) : un
# programme d'un autre compte qui tiendrait le port n'est jamais adopté.

# Forme d'un nonce (`security.new_launch_token`) : un fichier abîmé ne doit
# pas finir dans l'adresse d'ouverture.
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{16,128}")
# Marque d'un fichier d'instance écrit par une version qui sait prouver son
# identité (B4, 0.2.9). Sans elle : version ≤ 0.2.8, rouverte à l'ancienne.
_PROOF_MARK = "proof"
# Après la première réponse d'une instance, le temps qu'elle écrive son fichier
# (elle le fait aussitôt, cf. `main`).
_INSTANCE_FILE_GRACE_S = 3.0


def _instance_file() -> Path:
    return Path(DB_PATH).parent / "instance.json"


def _instance_info() -> dict:
    try:
        info = json.loads(_instance_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return info if isinstance(info, dict) else {}


def _instance_token() -> str | None:
    token = _instance_info().get("token")
    return token if isinstance(token, str) and _TOKEN_RE.fullmatch(token) else None


def _write_instance(token: str) -> None:
    """Écrit puis renomme : un second lancement ne lit jamais un fichier à moitié écrit."""
    path = _instance_file()
    tmp = path.with_name(f".instance-{os.getpid()}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"pid": os.getpid(), "port": PORT, "token": token, _PROOF_MARK: 1}, handle)
        os.replace(tmp, path)
    except OSError:
        logger.debug("Fichier d'instance non écrit", exc_info=True)
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _clear_instance(token: str) -> None:
    path = _instance_file()
    try:
        if json.loads(path.read_text(encoding="utf-8")).get("token") == token:
            path.unlink()
    except (OSError, ValueError):
        pass


def _api_status(path: str, token: str | None) -> int | None:
    request = urllib.request.Request(f"http://{HOST}:{PORT}{path}")
    if token:
        request.add_header(security.TOKEN_HEADER, token)
    try:
        with _LOCAL.open(request, timeout=2) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except Exception:
        return None


def _fetch_proof(challenge: str) -> tuple[int | None, object]:
    """(statut, preuve) de `/api/health/instance` — sans jamais envoyer le nonce."""
    query = urllib.parse.urlencode({"challenge": challenge})
    request = urllib.request.Request(f"http://{HOST}:{PORT}{security.INSTANCE_PROOF_PATH}?{query}")
    try:
        with _LOCAL.open(request, timeout=2) as response:
            data = json.loads(response.read(4096))
            return response.status, data.get("proof") if isinstance(data, dict) else None
    except urllib.error.HTTPError as exc:
        return exc.code, None
    except Exception:
        return None, None


def _instance_proves(token: str) -> bool | None:
    """L'instance qui tient le port prouve-t-elle connaître CE nonce ? (B4)

    Elle renvoie `HMAC(nonce, défi)` pour un défi tiré ici : un programme d'un
    autre compte qui tiendrait le port ne le peut pas, et ne reçoit jamais le
    nonce. None : la route n'existe pas (404), instance d'avant la 0.2.9."""
    challenge = secrets.token_hex(32)
    status, proof = _fetch_proof(challenge)
    if status == 404:
        return None
    expected = security.compute_instance_proof(token, challenge)
    return status == 200 and isinstance(proof, str) and expected is not None and hmac.compare_digest(proof, expected)


def _owned_process_alive(pid: object) -> bool:
    """Le processus `pid` vit-il, et appartient-il à l'utilisateur ?

    Ne sert qu'à rouvrir une instance d'avant la 0.2.9, qui ne sait pas
    prouver son identité : son fichier d'instance doit désigner un processus
    vivant de ce compte. Jamais `os.kill` sous Windows : il y TERMINE le
    processus, quel que soit le signal."""
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0 or pid == os.getpid():
        return False
    if os.name == "nt":
        try:
            return _windows_process_alive(pid)
        except Exception:  # pragma: no cover - Windows seulement
            # Dans le doute, l'ancienne vérification n'est pas tentée : le
            # lancement dit « port occupé » plutôt que d'envoyer le nonce.
            logger.debug("État du processus %s illisible", pid, exc_info=True)
            return False
    try:
        os.kill(pid, 0)
    except OSError:  # ProcessLookupError (mort) ou PermissionError (autre compte)
        return False
    return True


def _windows_process_alive(pid: int) -> bool:  # pragma: no cover - Windows seulement
    """`OpenProcess` échoue sur le processus d'un autre compte (ACL par défaut)."""
    import ctypes
    from ctypes import wintypes

    process_query_limited_information = 0x1000
    still_active = 259
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # Types déclarés : un HANDLE est de la taille d'un pointeur, pas un `int` C.
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


def _reopenable(info: dict) -> str | None | bool:
    """Le nonce avec lequel rouvrir l'instance qui tient le port ; False sinon.

    1. Fichier d'instance présent : l'instance doit PROUVER qu'elle connaît
       son nonce avant qu'on le lui envoie. Une instance ≤ 0.2.8 (fichier sans
       marque, route de preuve inconnue) est rouverte comme avant, si son pid
       est un processus vivant de ce compte : une mise à jour lancée pendant
       que l'ancienne tourne la rouvre toujours.
    2. Sans nonce (None) : serveur de développement (`python -m server.main`),
       jamais dans une version empaquetée — elle ne parle qu'à des instances
       munies d'un nonce."""
    token = _instance_token()
    if token:
        verdict = _instance_proves(token)
        if verdict:
            return token
        if (
            verdict is None
            and not info.get(_PROOF_MARK)
            and _owned_process_alive(info.get("pid"))
            and _token_accepted(token)
        ):
            return token
    if not getattr(sys, "frozen", False) and _token_accepted(None):
        return None
    return False


def _token_accepted(token: str | None) -> bool:
    """L'instance qui tient le port accepte-t-elle ce nonce ?

    Vérifié sur `/api/health/database`, qui exige le nonce SANS toucher la base :
    une instance dont la base est refusée (« Mets à jour Meta-Capp »,
    server/database_guard.py) répond 503 sur tout le reste de l'API, et un
    second lancement doit quand même la rouvrir. Une instance d'avant la 0.2.8
    ne connaît pas cette route (404) : on retombe alors sur `/api/preferences`,
    qui exige le nonce elle aussi — une mise à jour lancée pendant que
    l'ancienne version tourne encore la rouvre comme avant."""
    status = _api_status("/api/health/database", token)
    if status == 404:
        status = _api_status("/api/preferences", token)
    return status == 200


def _claim_or_reopen(timeout: float = 15.0) -> tuple[socket.socket | None, str | None]:
    """Le port, ou l'instance qui le tient.

    (socket, None) : le port est à nous, on lance le serveur. (None, nonce) :
    une instance tourne, on rouvre SES pages avec SON nonce (None : serveur de
    dev sans nonce). Une instance qui démarre (double-clic impatient) a le
    temps de répondre puis d'écrire son fichier ; une instance qui se ferme
    (relance juste après avoir quitté — elle efface son fichier d'abord), celui
    de libérer le port. RuntimeError si le port reste tenu par un programme
    qu'on ne sait pas rouvrir."""
    deadline = time.monotonic() + timeout
    answered = False
    while True:
        sock = _claim_port()
        if sock is not None:
            return sock, None
        if _api_status("/api/health", None) == 200:
            if not answered:
                answered = True
                deadline = min(deadline, time.monotonic() + _INSTANCE_FILE_GRACE_S)
            reopen = _reopenable(_instance_info())
            if reopen is not False:
                return None, reopen
        if time.monotonic() >= deadline:
            break
        time.sleep(0.3)
    if answered:
        raise RuntimeError(
            f"Le port {PORT} est occupé par une autre instance de Meta-Capp qu'on ne peut pas "
            "rouvrir. Ferme-la (ou redémarre l'ordinateur) puis relance."
        )
    raise RuntimeError(
        f"Le port {PORT} est occupé par un autre programme. Ferme-le (ou redémarre "
        "l'ordinateur) puis relance."
    )


def _import_into_running_instance(path: str, token: str | None) -> int | None:
    """Importe par l'API de l'instance existante : elle reste le SEUL écrivain
    de la base SQLite (cf. CLAUDE.md, mono-process)."""
    body = json.dumps({"path": path}).encode()
    request = urllib.request.Request(
        f"http://{HOST}:{PORT}/api/library/import", data=body, method="POST",
        headers={"Content-Type": "application/json"},
    )
    if token:
        request.add_header(security.TOKEN_HEADER, token)
    try:
        with _LOCAL.open(request, timeout=120) as response:
            return int(json.loads(response.read()).get("id"))
    except Exception:
        logger.exception("Import impossible : %s", path)
        return None


# ── Fenêtre native ou navigateur ────────────────────────────────────────────

# Moteurs que pywebview accepte encore mais qui n'exécutent pas le bundle
# (React 18, ES2020) : la fenêtre s'ouvrirait, blanche.
#   mshtml   : Internet Explorer 11, repli de pywebview sous Windows SANS WebView2
#   qtwebkit : QtWebKit, abandonné depuis 2016
_LEGACY_RENDERERS = {"mshtml", "qtwebkit"}


def _native_window_unavailable() -> str | None:
    """Pourquoi aucune fenêtre native ne peut s'ouvrir — ou None si elle le peut.

    C'est `guilib.initialize()` que `webview.start()` appelle de toute façon :
    on le fait AVANT, pour choisir la coque au lieu d'échouer après."""
    if sys.platform.startswith("linux") and not (
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    ):
        return "aucun affichage graphique (session sans DISPLAY ni WAYLAND_DISPLAY)"
    try:
        # `from webview import guilib` rendrait l'ATTRIBUT `webview.guilib`
        # (None tant que `start()` n'a pas tourné), pas le sous-module.
        from webview.guilib import initialize

        lib = initialize()
    except Exception as exc:
        return f"aucun moteur web natif utilisable ({exc})"
    renderer = getattr(lib, "renderer", "") or ""
    if renderer in _LEGACY_RENDERERS:
        return f"moteur web natif trop ancien ({renderer})"
    if renderer == "gtkwebkit2":
        # `initialize()` vient de créer l'application GTK SANS menu : le menu
        # n'est connu qu'à `webview.start(menu=…)`, dont le `setup_app()` ne
        # refait rien une fois `_app` posé (webview/platforms/gtk.py) — la barre
        # de menu disparaissait sous Linux. Jamais enregistrée ni lancée, elle
        # est simplement oubliée : `start()` la recrée, avec le menu.
        lib._app = None
    return None


def _allow_downloads() -> None:
    """Les liens `download` de la page s'enregistrent sur le disque.

    pywebview 6.2.1 les ignore par défaut (`ALLOW_DOWNLOADS = False`) : dans la
    fenêtre native, Réglages ▸ Données ▸ Exporter et l'export du carnet du
    lecteur ne faisaient rien — et un `.md` se serait affiché comme une page.
    Autorisés, le système ouvre son panneau d'enregistrement : rien n'est écrit
    sans un clic de l'utilisateur, et aucune fonction Python n'est exposée au
    JavaScript pour autant (`pick_pdf` reste la seule)."""
    webview.settings["ALLOW_DOWNLOADS"] = True


def _deny_file_urls() -> None:
    """Une page `file://` ne lit pas les autres fichiers (B4).

    pywebview 6.2.1 laisse `ALLOW_FILE_URLS` à True, qu'il traduit en
    `allowFileAccessFromFileURLs` (WebKit) et `--allow-file-access-from-files`
    (WebView2) : un fichier HTML déposé sur la fenêtre, page sans CSP, pouvait
    lire d'autres fichiers locaux. L'appli ne charge jamais de `file://`."""
    webview.settings["ALLOW_FILE_URLS"] = False


def _run_native(start_url: str) -> None:
    _guard_external_links()
    _allow_downloads()
    _deny_file_urls()
    api = NativeApi()
    _create_window(start_url, api)
    # La langue du menu est celle qu'a restaurée le lifespan du serveur : le
    # menu est construit APRÈS `_wait_until_ready()`, donc après cette
    # restauration. Sans cet ordre, le menu serait toujours en français.
    webview.start(menu=_build_menu(api))  # bloque sur le thread principal (macOS)


def _run_in_browser(
    start_url: str,
    reason: str,
    server_thread: threading.Thread | None,
    stop: Callable[[], None] | None = None,
) -> None:
    """Ouvre l'interface dans le navigateur par défaut, puis garde le serveur
    en vie jusqu'à ce qu'il s'arrête : « Quitter Meta-Capp », plus aucun onglet
    ouvert depuis quelques minutes (`services/lifecycle`, via `stop`), ou
    Ctrl+C. Les gardes du serveur (Host, Origin, nonce en en-tête, compte
    propriétaire sous Linux) sont exactement celles de la fenêtre native ; seul manque
    le dialogue de fichier natif, remplacé par un envoi de fichier
    (`POST /api/library/upload`, `frontend/src/api/platform.ts`)."""
    import webbrowser

    logger.warning("Fenêtre native indisponible : %s — ouverture dans le navigateur.", reason)
    _guard_external_links()
    if server_thread is not None and stop is not None:
        # AVANT d'ouvrir l'onglet : sa connexion de présence doit trouver le
        # mode navigateur actif, et le compte à rebours couvre déjà le cas où
        # aucun navigateur ne s'ouvre.
        lifecycle.enable_browser_mode(stop)
    opened = False
    try:
        opened = bool(webbrowser.open(start_url))
    except Exception:
        logger.debug("webbrowser.open a échoué", exc_info=True)
    # `print` et non `logger` : l'adresse porte le nonce, que le filtre des logs
    # caviarde — et c'est précisément ce qu'il faut pouvoir copier ici.
    print(t("desktop.browser_mode", url=start_url), flush=True)
    if not opened:
        print(t("desktop.browser_not_opened"), flush=True)
    if server_thread is None:
        return  # instance déjà lancée ailleurs : c'est elle qui sert la page
    print(t("desktop.browser_quit", minutes=round(BROWSER_AUTO_STOP_S / 60)), flush=True)
    try:
        while server_thread.is_alive():
            server_thread.join(0.5)
    except KeyboardInterrupt:
        pass


def main(pdf_path: str | None = None, debug: bool = False) -> None:
    # Logging fichier + console (rotation) : indispensable en app packagée pour
    # que « Exporter les logs » ait de la matière (diagnostic sur consentement).
    from config.logging_config import setup_logging

    setup_logging(debug=debug)
    # pywebview pose son propre handler console (« [pywebview] … ») ET propage au
    # logger racine : chaque message s'affichait deux fois, et sa copie à lui
    # échappait au caviardage (S8). Les handlers de l'app suffisent.
    logging.getLogger("pywebview").handlers.clear()
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--server-only",
        action="store_true",
        help="Serveur seul, sans fenêtre (smoke test CI) ; un lancement normal le rouvre",
    )
    parser.add_argument(
        "--browser",
        action="store_true",
        help="Ouvrir l'interface dans le navigateur par défaut plutôt que dans une fenêtre native",
    )
    # parse_known_args : lancé directement, argv peut contenir les options de
    # main.py (--debug, pdf) — elles sont déjà traitées par l'appelant.
    args, _ = parser.parse_known_args()
    browser_requested = args.browser or os.environ.get("METACAPP_BROWSER") == "1"

    if args.server_only:
        _serve_headless()
        return

    _build_frontend_if_needed()

    try:
        listener, existing_token = _claim_or_reopen()
    except RuntimeError as exc:
        logger.error("%s", exc)
        print(str(exc), file=sys.stderr, flush=True)
        sys.exit(1)

    holder: dict = {}
    server_thread: threading.Thread | None = None
    if listener is None:
        # Une instance tient déjà le port : on rouvre SES pages, avec SON nonce.
        launch_token = existing_token
        register_secret(launch_token)
        logger.info("Meta-Capp tourne déjà : réouverture de l'instance existante.")
        doc_id = _import_into_running_instance(pdf_path, launch_token) if pdf_path else None
    else:
        # S1 : nonce de lancement — généré ici, exigé par l'API/WS, transmis au
        # frontend via l'URL d'ouverture (il le range dans le stockage de
        # l'origine, isolé par port, et le joint à chaque requête : B4).
        launch_token = security.new_launch_token()
        security.set_launch_token(launch_token)
        # L'URL d'ouverture le porte en clair et pywebview la journalise en --debug :
        # les logs sont exportables (« Exporter les logs »), le nonce n'y va pas.
        register_secret(launch_token)

        server_thread = threading.Thread(target=_serve, args=(holder, listener), daemon=True)
        server_thread.start()

        if not _wait_until_ready():
            logger.error("Le serveur local n'a pas démarré à temps.")
            sys.exit(1)
        _write_instance(launch_token)
        # Document passé en argument : importé côté serveur, puis ouvert
        # directement dans le lecteur (deep-link) plutôt que sur l'accueil.
        doc_id = _open_document(pdf_path) if pdf_path else None

    route = f"/reader/{doc_id}" if doc_id else "/"
    start_url = f"http://{HOST}:{PORT}{route}" + (f"?lt={launch_token}" if launch_token else "")

    try:
        reason = "demandé (--browser)" if browser_requested else _native_window_unavailable()
        if reason is None:
            try:
                _run_native(start_url)
            except Exception as exc:
                # Moteur présent mais fenêtre impossible (pilote graphique,
                # bibliothèque système manquante) : l'application reste utilisable.
                logger.exception("La fenêtre native n'a pas pu s'ouvrir")
                reason = f"la fenêtre native n'a pas pu s'ouvrir ({exc})"
        if reason is not None:
            _run_in_browser(start_url, reason, server_thread, lambda: _stop_server(holder))
    finally:
        if server_thread is not None:
            _clear_instance(launch_token)
            _stop_server(holder)


def _serve_headless() -> None:
    """`--server-only` : le serveur seul, sans fenêtre (smoke test de la CI).

    Le binaire empaqueté le propose aussi : il sert la VRAIE base de
    l'utilisateur. Il était lancé sans nonce, donc toute l'API s'ouvrait à
    n'importe quel client local sans `Origin` — un autre compte de la machine
    compris (B4). Il passe désormais par le même chemin qu'un lancement normal :
    port réservé (sans écraser le fichier d'une instance qui tourne), nonce
    exigé, fichier d'instance écrit, puis effacé à l'arrêt. Le nonce n'est
    jamais affiché : un lancement normal rouvre ce serveur."""
    listener = _claim_port()
    if listener is None:
        message = f"Le port {PORT} est déjà tenu (Meta-Capp tourne déjà ?)."
        logger.error("%s", message)
        print(message, file=sys.stderr, flush=True)
        sys.exit(1)
    launch_token = security.new_launch_token()
    security.set_launch_token(launch_token)
    register_secret(launch_token)
    holder: dict = {}
    server_thread = threading.Thread(target=_serve, args=(holder, listener), daemon=True)
    server_thread.start()
    try:
        if not _wait_until_ready():
            logger.error("Le serveur local n'a pas démarré à temps.")
            sys.exit(1)
        _write_instance(launch_token)
        print(t("desktop.server_only", url=_APP_ORIGIN), flush=True)
        while server_thread.is_alive():
            server_thread.join(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        _clear_instance(launch_token)
        _stop_server(holder)


def _stop_server(holder: dict) -> None:
    """Demande l'arrêt d'uvicorn ; sûr depuis n'importe quel thread (uvicorn
    lit le drapeau à chaque tour de sa boucle)."""
    server = holder.get("server")
    if server is not None:
        server.should_exit = True


if __name__ == "__main__":
    main()
