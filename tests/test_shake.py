"""Rocked by hand, or only knocked, pushed or unloaded (shake.py): from turn rates over time."""
import math
import random

import pytest

from amr_cockpit import shake

HZ = 10  # a Kachaka's gyroscope gives about this many a second


def when(rate, secs=6.0, hz=HZ):
    """When `rate(t)` (rad/s) is taken for rocking, or None."""
    s = shake.Swings()
    return next((k / hz for k in range(int(secs * hz)) if s.add(100 + k / hz, rate(k / hz))), None)


@pytest.mark.parametrize("hz", [HZ, 50])
@pytest.mark.parametrize("beat,strength", [(0.8, 0.4), (1.5, 0.5), (2.0, 1.5)])
def test_rocked_from_side_to_side_it_knows_within_a_few_swings(beat, strength, hz):
    noise = random.Random(1)
    at = when(lambda t: strength * math.sin(2 * math.pi * beat * t) + noise.gauss(0, 0.01), hz=hz)
    assert at is not None and 1.5 / beat <= at <= 3.2 / beat


@pytest.mark.parametrize("name,rate", [
    ("still", lambda t: 0.01 * math.sin(40 * t)),
    ("knocked: it dies away", lambda t: 0.9 * math.exp(-4 * t) * math.sin(2 * math.pi * 2 * t)),
    ("pushed round", lambda t: 0.5 if t < 1.5 else 0.0),
    ("turned there and back", lambda t: 0.6 if t < 1.5 else -0.6 if t < 3 else 0.0),
    ("things taken off, a jolt each", lambda t: 0.3 * math.exp(-12 * (t % 1.4)) * (1 if int(t / 1.4) % 2 else -1)),
    ("a motor's shiver", lambda t: 0.1 * math.sin(2 * math.pi * 12 * t)),
])
def test_other_things_that_move_it_are_not_that(name, rate):
    assert when(rate) is None and when(rate, hz=50) is None, name


def test_a_hand_is_uneven():
    at = when(lambda t: [2.0, 1.2, 0.8, 1.0, 0.5, 0.9, 1.3, 1.0][min(int(t / 0.35), 7)] * math.sin(math.pi * t / 0.35))
    assert at is not None and at < 2.0


def test_a_gap_in_the_readings_begins_again():
    s = shake.Swings()
    for k in range(HZ):  # one second of rocking, then nothing for ten, then a little more
        assert not s.add(k / HZ, 0.5 * math.sin(2 * math.pi * 1.2 * k / HZ))
    assert not any(s.add(11 + k / HZ, 0.5 * math.sin(2 * math.pi * 1.2 * k / HZ)) for k in range(HZ))


def test_somebody_who_pauses_between_one_there_and_back_and_the_next():
    def rate(t):  # there, back and there, a second's rest, and again: how people were seen to do it
        k = t % 2.0
        return math.sin(2 * math.pi * k / 0.6) if k < 0.9 else 0.0
    at = when(rate)
    assert at is not None and at < 3.5
