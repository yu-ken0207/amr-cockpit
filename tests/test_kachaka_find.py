"""Finding a Kachaka at another address, recognised by its serial number (adapters/kachaka_find.py)."""
import socket
import time

from amr_cockpit.adapters import kachaka, kachaka_find
from amr_cockpit.adapters.base import RobotAdapter


def test_the_known_addresses_come_first_then_the_rest_of_their_networks():
    hosts = kachaka_find.neighbours(["192.0.2.168", "192.0.2.84", "robot.local"])
    assert hosts[:3] == ["192.0.2.168", "192.0.2.84", "robot.local"]
    assert len(hosts) == 3 + 254 - 2 and "192.0.2.1" in hosts and "192.0.2.0" not in hosts
    assert len(set(hosts)) == len(hosts)


def test_only_the_robot_with_the_serial_number_counts():
    seen = {"192.0.2.20": "OTHER-KACHAKA", "192.0.2.84": "KP-0001"}

    def probe(hosts, port):
        assert port == 26400
        return [h for h in hosts if h in seen]

    assert kachaka_find.find("KP-0001", ["192.0.2.168"], 26400, seen.get, probe) == "192.0.2.84"
    assert kachaka_find.find("NOT-HERE", ["192.0.2.168"], 26400, seen.get, probe) is None


def test_an_open_port_is_found_and_a_closed_one_is_not():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    port = server.getsockname()[1]
    try:
        assert kachaka_find.open_ports(["127.0.0.2", "127.0.0.1"], port) == ["127.0.0.1"]
    finally:
        server.close()


def test_the_memory_keeps_the_serial_number_and_last_address(tmp_path):
    path = tmp_path / "kachaka.json"
    m = kachaka_find.Memory(path)
    assert (m.serial, m.host) == (None, None)
    m.keep("KP-0001", "192.0.2.84")
    again = kachaka_find.Memory(path)
    assert (again.serial, again.host) == ("KP-0001", "192.0.2.84")
    path.write_text("not json")
    assert kachaka_find.Memory(path).serial is None


def adapter(tmp_path, answers, serial=None, host=None):
    """An adapter whose robots answer as `answers` says (address: serial number), without a network."""
    r = kachaka.KachakaAdapter.__new__(kachaka.KachakaAdapter)
    RobotAdapter.__init__(r)
    r.port = 26400
    r.memory = kachaka_find.Memory(tmp_path / "kachaka.json")
    if serial:
        r.memory.keep(serial, host)
    r.serial = r.memory.serial
    r._serial_at = answers.get
    r._stub = lambda h: f"stub for {h}"
    return r


def test_starting_uses_the_robot_where_it_answers_and_never_another_one(tmp_path):
    r = adapter(tmp_path, {"192.0.2.84": "KP-0001"}, "KP-0001", "192.0.2.84")
    assert r._pick(["192.0.2.168", r.memory.host]) == "192.0.2.84"  # the config's address is stale
    r = adapter(tmp_path, {"192.0.2.168": "OTHER-KACHAKA"}, "KP-0001", "192.0.2.84")
    assert r._pick(["192.0.2.168", r.memory.host]) == "192.0.2.84"  # silent, but not the other robot
    r = adapter(tmp_path, {"192.0.2.168": "KP-0001"})
    assert r._pick(["192.0.2.168"]) == "192.0.2.168" and r.serial == "KP-0001"  # learnt on first sight
    assert kachaka_find.Memory(tmp_path / "kachaka.json").host == "192.0.2.168"


def test_a_silent_robot_is_looked_for_and_followed_to_its_new_address(tmp_path, monkeypatch):
    r = adapter(tmp_path, {}, "KP-0001", "192.0.2.168")
    r.host, r.stub, r._tree, r.error_catalog = "192.0.2.168", "old stub", {"x": 1}, {1: {}}
    told, looked = [], []
    r.moved = lambda old, new: told.append((old, new))

    def find(serial, known, port, serial_of):
        looked.append((serial, known))
        return "192.0.2.84"

    monkeypatch.setattr(kachaka_find, "find", find)
    now = time.monotonic()
    r._heard = r._searched = now - 10
    r._look_elsewhere()
    assert looked == []  # not silent long enough
    r._heard = r._searched = now - kachaka.SEARCH_EVERY_S - 1
    r._look_elsewhere()
    assert looked == [("KP-0001", ["192.0.2.168", "192.0.2.168"])]
    assert (r.host, r.stub, told) == ("192.0.2.84", "stub for 192.0.2.84", [("192.0.2.168", "192.0.2.84")])
    assert kachaka_find.Memory(tmp_path / "kachaka.json").host == "192.0.2.84"
    r._look_elsewhere()
    assert len(looked) == 1  # not again so soon
