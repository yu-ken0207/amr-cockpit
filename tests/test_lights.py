"""The back light as a reversing light."""
from amr_cockpit.lights import HOLD_S, LEVEL, ReversingLight


class Light:
    def __init__(self, level=None):
        self.level, self.calls = level, []

    def set(self, which, intensity):
        self.calls.append((which, intensity))
        self.level = intensity


def make(level=None):
    light = Light(level)
    return light, ReversingLight(light.set, lambda: light.level)


def test_on_while_reversing_and_off_a_while_after():
    light, r = make()
    r.tick(True, 10.0)
    assert light.level == LEVEL
    r.tick(False, 11.0)
    r.tick(True, 12.0)  # backing and filling: it stays on
    r.tick(False, 12.0 + HOLD_S - 0.1)
    assert light.level == LEVEL
    r.tick(False, 12.0 + HOLD_S + 0.1)
    assert light.level == 0 and light.calls == [("back", LEVEL), ("back", 0)]


def test_a_light_someone_turned_on_is_left_as_it_is():
    light, r = make(level=120)
    r.tick(True, 10.0)
    r.tick(False, 30.0)
    assert light.calls == []


def test_turned_off_while_reversing_it_stays_off_until_reversing_stops_for_a_while():
    light, r = make()
    r.tick(True, 10.0)
    r.taken()
    light.set("back", 0)  # the driver turns it off
    r.tick(True, 11.0)
    r.tick(False, 12.0)
    r.tick(True, 13.0)
    assert light.level == 0
    r.tick(False, 13.0 + HOLD_S + 0.1)
    r.tick(True, 30.0)  # another time
    assert light.level == LEVEL


def test_whoever_takes_it_over_learns_it_was_on_only_for_reversing():
    light, r = make()
    r.tick(True, 10.0)
    assert r.taken() is True  # a patrol starting now goes back to off at its end
    assert r.taken() is False
    r.tick(False, 30.0)
    assert light.level == LEVEL  # not turned off under whoever has it now
