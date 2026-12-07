# utils/paths.py — Classer un chemin sans jamais toucher au disque ni au réseau.
#
# Sous Windows, le moindre accès à un chemin réseau (`os.stat`, `realpath`)
# peut contacter l'hôte qu'il nomme et lui présenter les identifiants de
# l'utilisateur (NTLM). Un chemin qui vient d'ailleurs, celui d'une sauvegarde
# restaurée par exemple, se classe donc d'abord ici, par son seul texte.
from __future__ import annotations

import os
import re

# `\\?\C:\…` : un chemin local long, que `realpath` peut rendre sous Windows
# au-delà de 260 caractères. C'est le seul préfixe `\\` qui reste sur la machine.
_LOCAL_LONG_PATH = re.compile(r"\\\\\?\\[A-Za-z]:\\")
_WINDOWS_DRIVE_PATH = re.compile(r"[A-Za-z]:\\")


def _backslashed(path: str) -> str:
    return path.lstrip().replace("/", "\\")


def is_network_path(path: object) -> bool:
    """Un chemin réseau ou de périphérique, quelle que soit son écriture :
    `\\\\hôte\\partage`, `//hôte/partage`, `\\\\?\\UNC\\…`, `\\\\.\\pipe\\…`,
    `\\??\\…`.

    Vaut pour tous les systèmes : un document importé ne vient jamais d'un
    partage réseau (la garde S2 confine aux dossiers de l'utilisateur), quelle
    que soit la machine qui a écrit le chemin."""
    if not isinstance(path, str):
        return False
    head = _backslashed(path)
    if _LOCAL_LONG_PATH.match(head):
        return False
    return head.startswith("\\\\") or head.startswith("\\??\\")


def is_local_absolute(path: object) -> bool:
    """Un chemin absolu de CE système, hors réseau.

    Faux pour le chemin d'un autre système (`C:\\…` sous macOS, `/Users/…` sous
    Windows) : une base restaurée depuis une autre machine en porte, qui ne
    désignent rien ici."""
    if not isinstance(path, str) or not path or "\x00" in path or is_network_path(path):
        return False
    if os.name == "nt":
        head = path.replace("/", "\\")
        return bool(_WINDOWS_DRIVE_PATH.match(head) or _LOCAL_LONG_PATH.match(head))
    return path.startswith("/")
