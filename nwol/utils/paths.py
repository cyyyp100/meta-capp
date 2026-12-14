# utils/paths.py — Classer un chemin sans jamais toucher au disque ni au réseau.
#
# Sous Windows, le moindre accès à un chemin réseau (`os.stat`, `realpath`)
# peut contacter l'hôte qu'il nomme et lui présenter les identifiants de
# l'utilisateur (NTLM). Un chemin qui vient d'ailleurs, celui d'une sauvegarde
# restaurée par exemple, se classe donc d'abord ici, par son seul texte.
from __future__ import annotations

import re

# `\\?\C:\…` : un chemin local long, que `realpath` peut rendre sous Windows
# au-delà de 260 caractères. C'est le seul préfixe `\\` qui reste sur la machine,
# et seulement écrit tel quel : Windows ne laisse sans normalisation QUE ce
# préfixe exact, en barres inverses. `//?/C:/…`, `\\?/…` ou `/\?\…` sont des
# chemins de périphérique qu'il normalise, avec le préfixe pour seule racine :
# `..` y retire le lecteur, et `//?/C:/../UNC/hôte/…` mène au partage
# (relectures de B3). Reconnu donc sur le texte d'origine, sans `/` ni
# composant `.` ou `..`.
_LOCAL_LONG_PATH = re.compile(r"\\\\\?\\[A-Za-z]:\\")
_DRIVE_ABSOLUTE = re.compile(r"[A-Za-z]:[\\/]")

# Le chemin d'un document qu'une restauration garde SANS Y TOUCHER (B3) : un
# chemin réseau, que l'application n'ouvre plus d'elle-même. `documents.path`
# devient `<unverified:ID>` + le chemin d'origine : un préfixe qu'aucun chemin
# enregistré ne porte (« < » est interdit dans un nom sous Windows, et ailleurs
# tout chemin enregistré est absolu). L'identifiant du document rend la marque
# UNIQUE, comme `documents.path` doit l'être : deux documents peuvent avoir eu le
# même chemin d'origine (un document marqué, puis le même fichier du partage
# rouvert après sa mise à jour, donc un autre document). Le document s'affiche
# introuvable ; le rouvrir lui rend un vrai chemin.
UNVERIFIED_PREFIX = "<unverified"
_UNVERIFIED_MARK = re.compile(r"<unverified(?::\d+)?>")


def _backslashed(path: str) -> str:
    return path.lstrip().replace("/", "\\")


def _is_local_long_path(path: str) -> bool:
    if not _LOCAL_LONG_PATH.match(path) or "/" in path:
        return False
    return not any(part in (".", "..") for part in path.split("\\")[3:])


def is_network_path(path: object) -> bool:
    """Un chemin réseau ou de périphérique, quelle que soit son écriture :
    `\\\\hôte\\partage`, `//hôte/partage`, `\\\\?\\UNC\\…`, `\\\\.\\pipe\\…`,
    `\\??\\…`, `//?/C:/../UNC/…`. Vaut pour tous les systèmes."""
    if not isinstance(path, str):
        return False
    if _is_local_long_path(path):
        return False
    head = _backslashed(path)
    return head.startswith("\\\\") or head.startswith("\\??\\")


def is_absolute_anywhere(path: object) -> bool:
    """Un chemin absolu sur au moins un système (`/…` sous macOS et Linux,
    `C:\\…` sous Windows), hors réseau.

    Une sauvegarde d'une autre machine porte les chemins absolus de SON
    système. Un chemin relatif (`../x`, `\\x`, `C:x`), lui, n'est jamais écrit
    par l'application, qui enregistre des chemins résolus : il se lirait par
    rapport au dossier courant du serveur."""
    if not isinstance(path, str) or not path or "\x00" in path or is_network_path(path):
        return False
    return path.startswith("/") or bool(_DRIVE_ABSOLUTE.match(path)) or _is_local_long_path(path)


def mark_unverified(path: str, doc_id: int) -> str:
    """La marque du document `doc_id` : une seule par document, même si le
    chemin était déjà marqué (sous un autre identifiant, ou par une version
    précédente)."""
    return f"<unverified:{int(doc_id)}>{unverified_original(path)}"


def is_unverified(path: object) -> bool:
    """Tout chemin qui commence comme une marque : jamais examiné."""
    return isinstance(path, str) and path.startswith(UNVERIFIED_PREFIX)


def unverified_original(path: str) -> str:
    """Le chemin d'origine d'un document marqué : de quoi dire où il était."""
    match = _UNVERIFIED_MARK.match(path) if isinstance(path, str) else None
    return path[match.end():] if match else path
