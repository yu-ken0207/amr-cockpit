"""Questions for an agent about what a camera sees (asks.py)."""
import threading
import time

from amr_cockpit import protocol as P
from amr_cockpit.asks import Asks


def test_without_an_agent_nothing_is_asked():
    sent = []
    a = Asks(sent.append)
    assert a.ask("check", "Is the door shut?", b"jpg", "front", timeout=0.2) is None and sent == []


def test_an_agent_answers_and_a_slow_one_is_not_waited_for():
    sent = []
    a = Asks(sent.append)
    a.agents(+1)

    def agent():
        while not sent:
            time.sleep(0.01)
        q = sent[-1]
        assert a.photo(q.id) == b"jpg" and q.kind == "check" and q.x == 1.0
        a.answer(q.id, P.AskAnswer(answer="no", note="the door stands open"))
    threading.Thread(target=agent, daemon=True).start()
    got = a.ask("check", "Is the door shut?", b"jpg", "front", (1.0, 2.0, 0.5), timeout=3)
    assert got is not None and got.answer == "no" and "open" in got.note
    t0 = time.time()
    assert a.ask("find", "Is there a cardboard box?", b"jpg", "front", timeout=0.3) is None
    assert time.time() - t0 < 1.0
    assert not a.answer("nope", P.AskAnswer(answer="yes"))
