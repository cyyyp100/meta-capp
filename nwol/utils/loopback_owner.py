# utils/loopback_owner.py — Le compte derrière une connexion locale (B4, Linux).
#
# 127.0.0.1 est partagé par TOUS les comptes de la machine : un port local n'a
# pas de propriétaire visible pour qui s'y connecte. Sous Linux, le noyau le
# publie pourtant : `/proc/net/tcp` (et `tcp6`) liste chaque socket TCP avec
# ses deux bouts et le uid du compte qui l'a créée. Une socket acceptée par un
# serveur hérite du uid de la socket d'écoute, donc du compte du serveur.
#
# Deux usages, deux politiques :
#   * notre serveur (8756) ne répond qu'aux connexions de notre compte ou de
#     root (`client_is_trusted`) : un jeton lu dans la ligne de commande du
#     navigateur par un autre compte ne lui sert à rien ;
#   * avant d'envoyer quoi que ce soit à Ollama (11434), l'appli vérifie que
#     la connexion aboutit chez notre compte, chez root ou chez un compte
#     système (`server_is_trusted`) : l'installateur officiel crée `ollama`.
#
# On ne sait pas toujours répondre, et la réponse est alors `None` : la
# vérification s'efface, les autres gardes (le nonce d'abord) restent seules
# juges. C'est le cas ailleurs que sous Linux, quand la table est illisible,
# quand notre PROPRE bout n'y figure pas (WSL1, bac à sable), et quand l'AUTRE
# bout n'y figure pas. Sur un noyau ordinaire, la socket d'un autre compte de la
# machine y est toujours ; un bout absent vient d'ailleurs : d'une autre machine
# virtuelle (WSL2 en réseau « miroir » : navigateur ou Ollama de Windows), ou
# d'un noyau durci qui cache les sockets des autres comptes — et qui cache
# alors aussi leurs lignes de commande, d'où le nonce ne peut plus fuir.
from __future__ import annotations

import functools
import logging
import os
import socket
import struct
import sys

logger = logging.getLogger(__name__)

TCP_TABLES = ("/proc/net/tcp", "/proc/net/tcp6")
LOGIN_DEFS = "/etc/login.defs"
# Premier uid d'un compte humain quand `/etc/login.defs` ne le dit pas.
DEFAULT_UID_MIN = 1000
ROOT_UID = 0
# Réponse de `_peer_uid` quand l'autre bout n'est plus tenu par aucun processus
# (inode 0) : socket en TIME_WAIT ou orpheline après `close()`. Le noyau y
# imprime un uid qui ne prouve rien — 0 pour une socket en TIME_WAIT — : un
# autre compte qui écrit sa requête puis ferme aussitôt passerait pour root.
# Un tel client ne lira jamais la réponse : on refuse.
ORPHANED = -1
# Même réponse quand NOTRE bout a disparu de la table alors que ce noyau y
# montre nos connexions (`lists_own_sockets`) : l'autre bout a fermé par un RST
# (`SO_LINGER` à 0), ce qui retire les deux lignes d'un coup. Sans cette règle,
# la garde « ne savait pas » et s'effaçait — et la requête déjà reçue passait.

_warned_unknown = False


def supported() -> bool:
    """La table des sockets n'existe que sous Linux."""
    return sys.platform.startswith("linux")


def _endpoint_keys(ip: str, port: int) -> frozenset[str]:
    """Les écritures possibles de `ip:port` dans `/proc/net/tcp[6]`.

    Le noyau imprime l'adresse comme des entiers de 32 bits dans l'ordre de la
    machine (`0100007F` pour 127.0.0.1 sur x86) et le port en hexadécimal. Une
    socket IPv6 à double pile qui parle IPv4 y figure sous `::ffff:a.b.c.d`."""
    try:
        packed = socket.inet_aton(ip)
    except (OSError, TypeError):
        return frozenset()  # pas une adresse IPv4 (client de test…)
    if not 0 <= int(port) <= 0xFFFF:
        return frozenset()
    v4 = "%08X" % struct.unpack("=I", packed)[0]
    mapped = "".join("%08X" % word for word in struct.unpack("=4I", b"\0" * 10 + b"\xff\xff" + packed))
    return frozenset({f"{v4}:{int(port):04X}", f"{mapped}:{int(port):04X}"})


# États dans la table (colonne `st`).
_ESTABLISHED = "01"
_LISTEN = "0A"
_ANY_V6 = "0" * 32


def _listen_keys(port: int) -> frozenset[str]:
    """Les écritures possibles d'une écoute sur `port` : adresse locale, toutes
    les adresses (0.0.0.0), ou `::` en IPv6."""
    return _endpoint_keys("127.0.0.1", port) | _endpoint_keys("0.0.0.0", port) | {f"{_ANY_V6}:{int(port):04X}"}


def _rows() -> list[tuple[str, str, str, str, str]] | None:
    """(bout local, bout distant, uid, inode, état) de chaque socket ; None si
    aucune table n'est lisible."""
    rows: list[tuple[str, str, str, str, str]] = []
    readable = False
    for path in TCP_TABLES:
        try:
            with open(path, encoding="ascii", errors="replace") as handle:
                readable = True
                next(handle, None)  # en-tête
                for line in handle:
                    parts = line.split()
                    if len(parts) > 9:
                        rows.append((parts[1].upper(), parts[2].upper(), parts[7], parts[9], parts[3].upper()))
        except OSError:
            continue
    return rows if readable else None


def _peer_uid(own: tuple[str, int], peer: tuple[str, int], *, peer_is_server: bool = False) -> int | None:
    """uid de la socket à l'AUTRE bout de la connexion `own` ↔ `peer` ; None :
    on ne peut pas savoir (voir l'en-tête du module) ; `ORPHANED` : ce bout
    n'est plus tenu par aucun processus, son uid ne vaut rien."""
    if not supported():
        return None
    own_keys, peer_keys = _endpoint_keys(*own), _endpoint_keys(*peer)
    if not own_keys or not peer_keys:
        return None
    rows = _rows()
    if rows is None:
        _warn_unknown("aucune table de sockets lisible")
        return None
    own_seen = False
    orphaned = False
    not_accepted = False
    peer_uid: int | None = None
    listen_keys = _listen_keys(peer[1])
    listen_uids: set[int] = set()
    for local, remote, uid, inode, st in rows:
        if peer_is_server and st == _LISTEN and local in listen_keys and inode != "0":
            found = _as_uid(uid, None)
            if found is not None:
                listen_uids.add(found)
        if local in own_keys and remote in peer_keys:
            own_seen = True
        elif local in peer_keys and remote in own_keys:
            if inode == "0":
                # Plus aucun processus ne tient la socket : son uid ne vaut
                # rien (0 en TIME_WAIT, et 0 aussi pour une connexion encore
                # dans la file d'`accept()` sur la plupart des noyaux).
                if st == _ESTABLISHED and peer_is_server:
                    not_accepted = True  # pas encore acceptée : l'écoute dira
                else:
                    orphaned = True
                continue
            peer_uid = _as_uid(uid, peer_uid)
    if not own_seen:
        if lists_own_sockets():
            return ORPHANED
        _warn_unknown("notre propre socket n'y figure pas")
        return None
    if peer_uid is None and not_accepted:
        # Le compte de la connexion pas encore acceptée est celui de la socket
        # d'écoute de ce port (elle a toujours son inode). Introuvable, ou
        # plusieurs écoutes de comptes différents (v6only, interface) dont on
        # ne sait laquelle a la connexion : refus.
        return next(iter(listen_uids)) if len(listen_uids) == 1 else ORPHANED
    if peer_uid is None and orphaned:
        return ORPHANED
    if peer_uid is None:
        _warn_unknown("l'autre bout n'y figure pas (autre machine virtuelle, noyau durci)")
    return peer_uid


_LISTS_OWN: bool | None = None
_PROBE_READS = 3


def lists_own_sockets() -> bool:
    """Ce noyau montre-t-il nos propres connexions locales dans la table ?
    Sondé par une connexion de nous à nous, au démarrage du serveur
    (`server.app`), et gardé. Faux sous WSL1 ou dans un bac à sable : notre
    bout absent n'y prouve alors rien. Une sonde qui n'a pas pu tourner (ports
    occupés par un autre compte…) n'est jamais gardée, et vaut Vrai sous
    Linux : la garde refuse plutôt que de s'effacer."""
    global _LISTS_OWN
    if _LISTS_OWN is not None:
        return _LISTS_OWN
    if not supported():
        return False
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(2)
            with socket.create_connection(listener.getsockname(), timeout=2) as client:
                accepted, _ = listener.accept()
                with accepted:
                    own = _endpoint_keys(*accepted.getsockname())
                    peer = _endpoint_keys(*client.getsockname())
                    # La lecture de la table n'est pas atomique : une ligne peut
                    # être sautée. « Non » n'est gardé qu'après trois lectures
                    # concordantes, la connexion de sonde restant ouverte.
                    for _attempt in range(_PROBE_READS):
                        rows = _rows()
                        if rows is None:
                            raise OSError("table illisible")
                        if any(local in own and remote in peer for local, remote, *_rest in rows):
                            _LISTS_OWN = True
                            return True
                    _LISTS_OWN = False
                    return False
    except OSError:
        logger.warning("Sonde de la table des sockets impossible : refus par prudence", exc_info=True)
        return True


def forget_probe() -> None:
    """Oublie le résultat de la sonde (tests)."""
    global _LISTS_OWN
    _LISTS_OWN = None


def _as_uid(value: str, current: int | None) -> int | None:
    try:
        return int(value)
    except ValueError:
        return current


def _warn_unknown(why: str) -> None:
    global _warned_unknown
    if not _warned_unknown:
        _warned_unknown = True
        logger.warning("Compte propriétaire des connexions locales invérifiable (%s) : vérification effacée.", why)


@functools.lru_cache(maxsize=1)
def uid_min() -> int:
    """Premier uid d'un compte humain (`UID_MIN` de `/etc/login.defs`)."""
    try:
        with open(LOGIN_DEFS, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                parts = line.split()
                if len(parts) >= 2 and parts[0] == "UID_MIN" and parts[1].isdigit():
                    return int(parts[1])
    except OSError:
        pass
    return DEFAULT_UID_MIN


def client_is_trusted(server_end: tuple[str, int], client_end: tuple[str, int]) -> bool | None:
    """Notre serveur : la connexion `client_end` → `server_end` vient-elle de
    notre compte (ou de root) ? None : on ne sait pas."""
    uid = _peer_uid(server_end, client_end)
    if uid is None:
        return None
    return uid != ORPHANED and uid in (os.getuid(), ROOT_UID)


def server_is_trusted(client_end: tuple[str, int], server_end: tuple[str, int]) -> bool | None:
    """Un service local (Ollama) : la socket qui a accepté notre connexion
    appartient-elle à notre compte, à root ou à un compte système ? Un compte
    système n'est créé que par root (paquet, installateur) : il ne vaut pas
    moins que root. None : on ne sait pas."""
    uid = _peer_uid(client_end, server_end, peer_is_server=True)
    if uid is None:
        return None
    if uid == ORPHANED:
        return False
    return uid in (os.getuid(), ROOT_UID) or uid < uid_min()
