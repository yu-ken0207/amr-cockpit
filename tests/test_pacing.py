"""Camera frames no faster than they get through, smaller when the link is slow (pacing.py)."""
import asyncio
import io

from PIL import Image

from amr_cockpit import pacing


def run(coro):
    return asyncio.run(coro)


def test_at_most_window_frames_on_the_way():
    async def go():
        pace = pacing.Pace()
        for _ in range(pacing.WINDOW):
            await asyncio.wait_for(pace.room(), 0.1)  # room at once
            pace.went(1000, 1000)
        waiting = asyncio.ensure_future(pace.room())
        await asyncio.sleep(0.05)
        assert not waiting.done()  # two on the way: the next waits
        pace.got(1)
        await asyncio.wait_for(waiting, 0.1)
    run(go())


def test_a_page_that_never_says_is_not_held_back_for_long(monkeypatch):
    monkeypatch.setattr(pacing, "ALONE_S", 0.1)

    async def go():
        pace = pacing.Pace()
        pace.went(1, 1)
        pace.went(1, 1)
        await asyncio.wait_for(pace.room(), 0.5)
    run(go())


def test_slow_frames_make_them_small_and_quick_ones_full_again(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(pacing.time, "monotonic", lambda: clock[0])
    pace = pacing.Pace()
    for n in range(1, 6):  # full frames taking a second each
        pace.went(90_000, 90_000)
        clock[0] += 1.0
        pace.got(n)
    assert pace.small
    for n in range(6, 30):  # small ones, a third of the bytes, taking 0.2 s: a full one would take 0.6 s
        pace.went(30_000, 90_000)
        clock[0] += 0.2
        pace.got(n)
    assert pace.small
    for n in range(30, 60):  # the link got quicker: small ones take 0.05 s, so a full one about 0.15 s
        pace.went(30_000, 90_000)
        clock[0] += 0.05
        pace.got(n)
    assert not pace.small


def test_word_for_frames_already_counted_or_not_sent_changes_nothing():
    pace = pacing.Pace()
    pace.went(1, 1)
    pace.got(5)
    pace.got(0)
    assert pace.seen == 0
    pace.got(1)
    assert pace.seen == 1


def test_paces_by_stream_and_a_closed_one_forgotten():
    paces = pacing.Paces()
    a = paces.open("a")
    a.went(1, 1)
    paces.seen("a", 1)
    paces.seen("nobody", 1)
    assert a.seen == 1
    paces.close("a", a)
    paces.seen("a", 2)
    assert a.seen == 1


def test_shrink_halves_the_picture():
    out = io.BytesIO()
    Image.new("RGB", (640, 360), (120, 30, 200)).save(out, "JPEG", quality=95)
    small = pacing.shrink(out.getvalue())
    with Image.open(io.BytesIO(small)) as im:
        assert im.size == (320, 180)
    assert len(small) < len(out.getvalue())


def test_state_messages_wait_while_a_page_that_says_has_too_many_on_the_way(monkeypatch):
    pace = pacing.StatePace()
    for _ in range(pacing.STATE_WINDOW + 5):  # a client that never says: every one goes
        assert pace.due()
        pace.went()
    pace.got(pace.sent)  # it says: from now on paced
    for _ in range(pacing.STATE_WINDOW):
        assert pace.due()
        pace.went()
    assert not pace.due()  # three on the way: the next waits, and a newer one goes instead
    pace.got(pace.sent - pacing.STATE_WINDOW + 1)
    assert pace.due()
    pace.got(10_000)  # more than were sent: as many as were
    assert pace.seen == pace.sent
    monkeypatch.setattr(pacing, "ALONE_S", 0.0)
    for _ in range(pacing.STATE_WINDOW):
        pace.went()
    assert pace.due()  # nothing heard for ALONE_S: one goes anyway


def test_a_page_that_says_gets_the_states_it_keeps_up_with(tmp_path):
    """Over the WebSocket: a page that says nothing gets ten a second; one that stops saying gets one in ALONE_S."""
    import json
    import time

    from fastapi.testclient import TestClient

    from amr_cockpit.adapters.mock import MockAdapter
    from amr_cockpit.config import Config
    from amr_cockpit.server import Cockpit, create_app

    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", allow_networks=["127.0.0.0/8"]), MockAdapter())
    ck.refresh_map()
    c = TestClient(create_app(ck), client=("127.0.0.1", 5000))

    def count(ws, seconds):
        n, end = 0, time.time() + seconds
        while time.time() < end:
            if json.loads(ws.receive_text())["t"] == "state":
                n += 1
        return n

    try:
        with c.websocket_connect("/ws") as ws:
            ws.receive_text()
            assert count(ws, 1.0) >= 7  # never said: all of them
            ws.send_text(json.dumps({"t": "state_seen", "n": 1}))  # says once, then falls silent: held back
            time.sleep(0.3)
            assert count(ws, 2.5) <= 1 + pacing.STATE_WINDOW + 2
    finally:
        ck.close()
