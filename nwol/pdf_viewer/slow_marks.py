# pdf_viewer/slow_marks.py — Documents trop lents pour PDFium (lot B, B5)
#
# Un PDF dont une page tient PDFium de longues secondes (voir
# `pdf_viewer/engine.py`) ne doit pas reprendre le verrou de lui-même : sa
# vignette de la bibliothèque est demandée sans que l'élève ait rien fait, à
# chaque affichage de la liste, et un rendu qui n'aboutit pas n'écrit aucun
# cache — elle se redemandait à chaque lancement.
#
# La marque est un petit fichier dans le dossier de cache des pages du document
# (`page_cache/<empreinte>/slow.json`, 0600 dans un dossier 0700), avec la
# taille et la date du fichier marqué : un PDF remplacé n'est plus considéré
# comme lent. Les purges des pages (`page_*.png`) ne la touchent pas.
from __future__ import annotations

import json
import logging
import os

logger = logging.getLogger("pdf_viewer.slow_marks")

_MARK_NAME = "slow.json"


class SlowDocument(Exception):
    """Rendu non lancé : le document est marqué lent (vignette, image au modèle)."""


def _mark_file(pdf_path: str):
    from pdf_viewer.page_renderer import page_cache_dir

    return page_cache_dir(pdf_path) / _MARK_NAME


def _signature(pdf_path: str) -> dict | None:
    try:
        stat = os.stat(pdf_path)
    except OSError:
        return None
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def mark(pdf_path: str) -> None:
    """Marque le document lent (son fichier tel qu'il est maintenant)."""
    signature = _signature(pdf_path)
    if signature is None:
        return
    target = _mark_file(pdf_path)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump(signature, out)


def is_marked(pdf_path: str) -> bool:
    """Vrai si ce fichier, tel qu'il est, a été marqué lent."""
    try:
        target = _mark_file(pdf_path)
        if not target.is_file():
            return False
        with open(target, encoding="utf-8") as handle:
            stored = json.load(handle)
    except (OSError, ValueError):
        return False
    return isinstance(stored, dict) and stored == _signature(pdf_path)


def clear(pdf_path: str) -> None:
    try:
        _mark_file(pdf_path).unlink(missing_ok=True)
    except OSError:
        logger.debug("Marque « lent » non effacée", exc_info=True)
