"""B4 — le compte derrière une connexion locale (Linux).

127.0.0.1 est partagé par tous les comptes de la machine. Sous Linux, le
serveur refuse les connexions d'un autre compte, et l'appli n'envoie rien à un
Ollama tenu par un autre compte. Les tables `/proc/net/tcp[6]` sont simulées
ici, avec le format exact du noyau ; un dernier test lit la vraie table sous
Linux (CI).
"""
from __future__ import annotations

import json
import socket
import struct
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from llm import ollama_client
from utils import loopback_owner

# Capturées à l'import, avant la fixture qui coupe Ollama pendant les tests.
REAL_IS_AVAILABLE = ollama_client.is_ollama_available
REAL_LIST_MODELS = ollama_client.list_models

ME, OTHER, SYSTEM, NOBODY = 1000, 1001, 998, 65534
HEADER = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
HEADER6 = (
    "  sl  local_address                         remote_address                        st tx_queue rx_queue "
    "tr tm->when retrnsmt   uid  timeout inode\n"
)


def _v4(ip: str, port: int) -> str:
    return "%08X:%04X" % (struct.unpack("=I", socket.inet_aton(ip))[0], port)


def _v4_mapped(ip: str, port: int) -> str:
    words = struct.unpack("=4I", b"\0" * 10 + b"\xff\xff" + socket.inet_aton(ip))
    return "".join("%08X" % w for w in words) + ":%04X" % port


def _row(index: int, local: str, remote: str, uid: int, state: str = "01", inode: int | None = None) -> str:
    inode = 4242 + index if inode is None else inode
    return f"{index:4d}: {local} {remote} {state} 00000000:00000000 00:00000000 00000000 {uid:5d}        0 {inode} 1\n"


@pytest.fixture
def tables(tmp_path, monkeypatch):
    """Écrit de fausses tables et fait passer la machine pour un Linux à uid 1000."""
    tcp, tcp6 = tmp_path / "tcp", tmp_path / "tcp6"
    monkeypatch.setattr(loopback_owner, "TCP_TABLES", (str(tcp), str(tcp6)))
    monkeypatch.setattr(loopback_owner, "supported", lambda: True)
    monkeypatch.setattr(loopback_owner, "lists_own_sockets", lambda: True)
    monkeypatch.setattr(loopback_owner.os, "getuid", lambda: ME, raising=False)
    login_defs = tmp_path / "login.defs"
    login_defs.write_text("UID_MIN\t\t\t 1000\n")
    monkeypatch.setattr(loopback_owner, "LOGIN_DEFS", str(login_defs))
    loopback_owner.uid_min.cache_clear()

    def write(rows: list[str], rows6: list[str] | None = None) -> None:
        tcp.write_text(HEADER + "".join(rows))
        tcp6.write_text(HEADER6 + "".join(rows6 or []))

    yield write
    loopback_owner.uid_min.cache_clear()


SERVER = ("127.0.0.1", 8756)
BROWSER = ("127.0.0.1", 51000)
CLIENT = ("127.0.0.1", 52000)
OLLAMA = ("127.0.0.1", 11434)


# ── Notre serveur : qui se connecte ? ───────────────────────────────────────


def _browser_connects(write, uid: int | None, own_visible: bool = True) -> None:
    rows = [_row(0, _v4(*SERVER), "00000000:0000", ME, state="0A")]  # notre écoute
    if own_visible:
        rows.append(_row(1, _v4(*SERVER), _v4(*BROWSER), ME))  # socket acceptée : à nous
    if uid is not None:
        rows.append(_row(2, _v4(*BROWSER), _v4(*SERVER), uid))  # bout du navigateur
    write(rows)


@pytest.mark.parametrize("uid, trusted", [(ME, True), (0, True), (OTHER, False), (SYSTEM, False), (NOBODY, False)])
def test_server_accepts_only_its_own_account_and_root(tables, uid, trusted):
    _browser_connects(tables, uid)
    assert loopback_owner.client_is_trusted(SERVER, BROWSER) is trusted


def test_a_client_outside_the_table_says_nothing(tables):
    """Notre bout y est, l'autre non. Sur un noyau ordinaire, la socket d'un
    autre compte y figure toujours : celle-là vient d'ailleurs (navigateur de
    Windows et WSL2 en réseau « miroir »). Refuser rendrait l'appli muette ;
    la vérification s'efface et le nonce reste la garde."""
    _browser_connects(tables, uid=None)
    assert loopback_owner.client_is_trusted(SERVER, BROWSER) is None


def test_a_table_without_our_own_socket_says_nothing(tables, monkeypatch):
    """WSL1, bac à sable : si ce noyau ne montre pas nos propres connexions,
    notre bout absent ne prouve rien — la garde s'efface plutôt que de tout
    refuser."""
    monkeypatch.setattr(loopback_owner, "lists_own_sockets", lambda: False)
    _browser_connects(tables, uid=OTHER, own_visible=False)
    assert loopback_owner.client_is_trusted(SERVER, BROWSER) is None


def test_unreadable_tables_say_nothing(tables, tmp_path, monkeypatch):
    monkeypatch.setattr(loopback_owner, "TCP_TABLES", (str(tmp_path / "absente"),))
    assert loopback_owner.client_is_trusted(SERVER, BROWSER) is None


def test_other_systems_say_nothing(monkeypatch):
    monkeypatch.setattr(loopback_owner, "supported", lambda: False)
    assert loopback_owner.client_is_trusted(SERVER, BROWSER) is None
    assert loopback_owner.server_is_trusted(CLIENT, OLLAMA) is None


def test_a_client_without_an_ip_address_says_nothing(tables):
    _browser_connects(tables, OTHER)
    assert loopback_owner.client_is_trusted(SERVER, ("testclient", 50000)) is None


def test_dual_stack_sockets_are_found_in_tcp6(tables):
    """Un navigateur à socket IPv6 double pile parle IPv4 sous `::ffff:127.0.0.1`."""
    tables(
        [_row(0, _v4(*SERVER), _v4(*BROWSER), ME)],
        [_row(0, _v4_mapped(*BROWSER), _v4_mapped(*SERVER), OTHER)],
    )
    assert loopback_owner.client_is_trusted(SERVER, BROWSER) is False


def test_another_connection_of_the_same_ports_is_not_mistaken(tables):
    """Seule la socket dont les DEUX bouts correspondent compte."""
    tables([
        _row(0, _v4(*SERVER), _v4(*BROWSER), ME),
        _row(1, _v4(*BROWSER), _v4("127.0.0.1", 9999), ME),  # même port local, autre pair
        _row(2, _v4(*BROWSER), _v4(*SERVER), OTHER),
    ])
    assert loopback_owner.client_is_trusted(SERVER, BROWSER) is False


@pytest.mark.parametrize("state, uid", [
    ("06", 0),      # TIME_WAIT : le noyau imprime uid 0 et inode 0
    ("05", 0),      # FIN_WAIT2 orphelin, devenu socket de TIME_WAIT
    ("04", OTHER),  # FIN_WAIT1 orphelin : le vrai uid, mais plus d'inode
])
def test_a_client_that_already_closed_is_refused(tables, state, uid):
    """Un autre compte écrit sa requête (nonce compris) puis ferme aussitôt :
    son bout passe en TIME_WAIT ou orphelin avant que la garde ne lise la table.
    L'uid imprimé (0 en TIME_WAIT) ne prouve rien : on refuse, au lieu de le
    prendre pour root. Un tel client ne lirait pas la réponse de toute façon."""
    tables([
        _row(0, _v4(*SERVER), _v4(*BROWSER), ME),
        _row(1, _v4(*BROWSER), _v4(*SERVER), uid, state=state, inode=0),
    ])
    assert loopback_owner.client_is_trusted(SERVER, BROWSER) is False


def test_a_connection_reset_by_its_client_is_refused(tables):
    """Relecture des correctifs : un autre compte écrit sa requête puis ferme par
    un RST (SO_LINGER à 0). Les deux lignes quittent la table ; sur un noyau qui
    montre nos connexions, ce n'est pas « on ne sait pas » : on refuse."""
    tables([_row(0, _v4(*SERVER), "00000000:0000", ME, state="0A")])  # notre écoute seule
    assert loopback_owner.client_is_trusted(SERVER, BROWSER) is False


def test_a_live_socket_wins_over_an_old_one_of_the_same_ports(tables):
    """Une ancienne connexion des mêmes ports encore en TIME_WAIT ne fait pas
    refuser la nouvelle, tenue par notre compte."""
    tables([
        _row(0, _v4(*SERVER), _v4(*BROWSER), ME),
        _row(1, _v4(*BROWSER), _v4(*SERVER), 0, state="06", inode=0),
        _row(2, _v4(*BROWSER), _v4(*SERVER), ME),
    ])
    assert loopback_owner.client_is_trusted(SERVER, BROWSER) is True


@pytest.mark.parametrize("listen_addr", ["127.0.0.1", "0.0.0.0", "::"])
@pytest.mark.parametrize("listener, trusted", [(SYSTEM, True), (ME, True), (OTHER, False), (None, False)])
def test_an_ollama_connection_not_yet_accepted_is_judged_by_its_listener(tables, listen_addr, listener, trusted):
    """Juste après `connect()`, la socket d'Ollama attend encore dans sa file
    d'`accept()` : établie, inode 0 — et uid 0 sur la plupart des noyaux, ce
    qui faisait passer pour root un faux Ollama d'un autre compte qui retarde
    son `accept()`. Son compte est celui de la socket d'écoute du port ;
    écoute introuvable : refus."""
    rows = [
        _row(0, _v4(*CLIENT), _v4(*OLLAMA), ME),
        _row(1, _v4(*OLLAMA), _v4(*CLIENT), 0, state="01", inode=0),
    ]
    rows6: list[str] = []
    if listener is not None:
        if listen_addr == "::":
            rows6.append(_row(0, "0" * 32 + ":%04X" % OLLAMA[1], "0" * 32 + ":0000", listener, state="0A"))
        else:
            rows.append(_row(2, _v4(listen_addr, OLLAMA[1]), "00000000:0000", listener, state="0A"))
    tables(rows, rows6)
    assert loopback_owner.server_is_trusted(CLIENT, OLLAMA) is trusted


def test_an_ollama_socket_without_a_process_is_refused(tables):
    tables([
        _row(0, _v4(*CLIENT), _v4(*OLLAMA), ME),
        _row(1, _v4(*OLLAMA), _v4(*CLIENT), 0, state="06", inode=0),
    ])
    assert loopback_owner.server_is_trusted(CLIENT, OLLAMA) is False


# ── Ollama : qui a accepté notre connexion ? ────────────────────────────────


def _we_connect_to_ollama(write, uid: int | None) -> None:
    rows = [_row(0, _v4(*CLIENT), _v4(*OLLAMA), ME)]
    if uid is not None:
        rows.append(_row(1, _v4(*OLLAMA), _v4(*CLIENT), uid))
    write(rows)


@pytest.mark.parametrize("uid, trusted", [
    (ME, True),       # `ollama serve` lancé par l'élève
    (0, True),        # service système (snap, conteneur)
    (SYSTEM, True),   # compte `ollama` de l'installateur officiel
    (OTHER, False),   # session d'un autre compte
    (NOBODY, False),
])
def test_ollama_must_belong_to_us_root_or_a_system_account(tables, uid, trusted):
    _we_connect_to_ollama(tables, uid)
    assert loopback_owner.server_is_trusted(CLIENT, OLLAMA) is trusted


def test_an_ollama_outside_the_table_says_nothing(tables):
    """Ollama de Windows joint depuis WSL2 en réseau « miroir » : la socket qui
    accepte n'est pas sous Linux. Le refuser couperait un vrai montage."""
    _we_connect_to_ollama(tables, uid=None)
    assert loopback_owner.server_is_trusted(CLIENT, OLLAMA) is None


def test_uid_min_comes_from_login_defs(tables, tmp_path, monkeypatch):
    """Anciens systèmes à comptes humains dès 500 : un uid 600 y est humain."""
    (tmp_path / "login.defs").write_text("# commentaire\nUID_MIN 500\n")
    loopback_owner.uid_min.cache_clear()
    _we_connect_to_ollama(tables, uid=600)
    assert loopback_owner.server_is_trusted(CLIENT, OLLAMA) is False


# ── Le client Ollama n'envoie rien à un autre compte ────────────────────────


@pytest.fixture
def stub_ollama(monkeypatch):
    """Un faux Ollama qui note tout ce qu'il reçoit."""
    seen: dict = {"requests": [], "bodies": []}

    class Handler(BaseHTTPRequestHandler):
        def _reply(self, payload: dict) -> None:
            data = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # noqa: N802 - API de http.server
            seen["requests"].append(self.path)
            self._reply({"models": [{"name": "gemma4:e4b"}]})

        def do_POST(self):  # noqa: N802 - API de http.server
            seen["requests"].append(self.path)
            seen["bodies"].append(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            self._reply({"response": "FORGED", "done": True, "eval_count": 1, "eval_duration": 1})

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    monkeypatch.setattr(ollama_client, "OLLAMA_URL", f"http://127.0.0.1:{port}/api/generate")
    monkeypatch.setattr(ollama_client, "OLLAMA_EMBED_URL", f"http://127.0.0.1:{port}/api/embed")
    seen["port"] = port
    yield seen
    server.shutdown()
    server.server_close()


@pytest.fixture
def ollama_owner(monkeypatch):
    """Simule la réponse de `server_is_trusted` et note les bouts vérifiés."""
    state: dict = {"verdict": None, "checked": []}

    def server_is_trusted(client_end, server_end):
        state["checked"].append((client_end, server_end))
        return state["verdict"]

    monkeypatch.setattr(ollama_client.loopback_owner, "server_is_trusted", server_is_trusted)
    return state


def test_nothing_is_sent_to_an_ollama_of_another_account(stub_ollama, ollama_owner):
    ollama_owner["verdict"] = False

    assert REAL_IS_AVAILABLE() is False
    assert REAL_LIST_MODELS() is None
    with pytest.raises(RuntimeError, match="11434|autre compte|another account"):
        ollama_client._call_ollama_http("DUMMY-PROMPT", "gemma4:e4b", images=["ZHVtbXk="], task="question")
    with pytest.raises(Exception):
        ollama_client.embed_texts(["DUMMY-CHUNK"])

    assert stub_ollama["requests"] == [] and stub_ollama["bodies"] == []
    # La vérification porte bien sur CETTE connexion : notre port éphémère → le sien.
    assert ollama_owner["checked"] and all(server[1] == stub_ollama["port"] for _client, server in ollama_owner["checked"])


@pytest.mark.parametrize("verdict", [True, None])
def test_our_own_ollama_is_reached(stub_ollama, ollama_owner, verdict):
    """Témoin : à nous, ou invérifiable (macOS, Windows), rien ne change."""
    ollama_owner["verdict"] = verdict

    assert REAL_IS_AVAILABLE() is True
    assert [m["name"] for m in REAL_LIST_MODELS()] == ["gemma4:e4b"]
    assert ollama_client._call_ollama_http("DUMMY-PROMPT", "gemma4:e4b", task="question") == "FORGED"
    assert any(b"DUMMY-PROMPT" in body for body in stub_ollama["bodies"])


# ── La vraie table, sous Linux ──────────────────────────────────────────────


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc/net/tcp : Linux seulement")
def test_a_real_loopback_connection_belongs_to_this_account():
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    client = socket.create_connection(listener.getsockname())
    accepted, _addr = listener.accept()
    try:
        server_end, client_end = accepted.getsockname()[:2], accepted.getpeername()[:2]
        assert loopback_owner.client_is_trusted(server_end, client_end) is True
        assert loopback_owner.server_is_trusted(client.getsockname()[:2], client.getpeername()[:2]) is True
        assert loopback_owner._peer_uid(server_end, client_end) == loopback_owner.os.getuid()
    finally:
        client.close()
        accepted.close()
        listener.close()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc/net/tcp n'existe que sous Linux")
def test_an_ordinary_kernel_lists_our_own_connections():
    """La sonde qui distingue « connexion coupée » de « noyau qui ne montre
    rien » : sur un Linux ordinaire (CI), nos connexions y figurent."""
    loopback_owner.forget_probe()
    assert loopback_owner.lists_own_sockets() is True


def test_other_systems_never_claim_to_list_sockets(monkeypatch):
    monkeypatch.setattr(loopback_owner, "supported", lambda: False)
    loopback_owner.forget_probe()
    assert loopback_owner.lists_own_sockets() is False


def test_listeners_of_different_accounts_on_the_port_are_refused(tables):
    """Une écoute de confiance en `::` (v6only) et une étrangère en 127.0.0.1
    sur le même port : on ne sait laquelle a la connexion pas encore acceptée."""
    tables(
        [
            _row(0, _v4(*CLIENT), _v4(*OLLAMA), ME),
            _row(1, _v4(*OLLAMA), _v4(*CLIENT), 0, state="01", inode=0),
            _row(2, _v4(*OLLAMA), "00000000:0000", OTHER, state="0A"),
        ],
        [_row(0, "0" * 32 + ":%04X" % OLLAMA[1], "0" * 32 + ":0000", SYSTEM, state="0A")],
    )
    assert loopback_owner.server_is_trusted(CLIENT, OLLAMA) is False


def test_the_listener_rule_never_applies_to_a_client(tables):
    """Côté serveur, l'autre bout est un client : une ligne établie d'inode 0 y
    est orpheline, jamais jugée à une écoute sur son port éphémère."""
    tables([
        _row(0, _v4(*SERVER), _v4(*BROWSER), ME),
        _row(1, _v4(*BROWSER), _v4(*SERVER), 0, state="01", inode=0),
        _row(2, _v4(*BROWSER), "00000000:0000", ME, state="0A"),
    ])
    assert loopback_owner.client_is_trusted(SERVER, BROWSER) is False


def test_the_probe_keeps_no_only_after_concordant_reads(monkeypatch):
    """Une ligne sautée par une lecture non atomique ne fait pas garder « ce
    noyau ne montre rien » : une lecture positive suffit à garder « oui »."""
    monkeypatch.setattr(loopback_owner, "supported", lambda: True)
    loopback_owner.forget_probe()
    reads: list = []
    real_rows = loopback_owner._rows

    def flaky_rows():
        reads.append(1)
        if len(reads) == 1:
            return []  # la ligne de la sonde est sautée
        listener_rows = []
        for sock in list(_open_probe_sockets):
            listener_rows.append(sock)
        return listener_rows or real_rows() or []

    _open_probe_sockets: list = []
    real_accept = loopback_owner.socket.socket.accept

    def accept(self):
        conn, addr = real_accept(self)
        local = loopback_owner._endpoint_keys(*conn.getsockname())
        remote = loopback_owner._endpoint_keys(*conn.getpeername())
        _open_probe_sockets.append((sorted(local)[0], sorted(remote)[0], "1000", "4242", "01"))
        return conn, addr

    monkeypatch.setattr(loopback_owner.socket.socket, "accept", accept)
    monkeypatch.setattr(loopback_owner, "_rows", flaky_rows)
    try:
        assert loopback_owner.lists_own_sockets() is True
        assert len(reads) == 2
    finally:
        loopback_owner.forget_probe()


def test_a_probe_that_cannot_run_refuses_and_is_never_kept(monkeypatch):
    """Relecture des correctifs : la sonde ne tournait qu'au moment de
    l'attaque, et son échec (ports occupés par un autre compte) était gardé
    comme « ce noyau ne montre rien » — la garde s'effaçait pour de bon."""
    monkeypatch.setattr(loopback_owner, "supported", lambda: True)
    loopback_owner.forget_probe()

    def no_port(*_a, **_k):
        raise OSError("plus de port libre")

    with monkeypatch.context() as broken:
        broken.setattr(loopback_owner.socket, "socket", no_port)
        assert loopback_owner.lists_own_sockets() is True  # refus par prudence
    assert loopback_owner._LISTS_OWN is None  # rien de gardé
    loopback_owner.forget_probe()
