"""The cockpit's own model for pictures (judge.py) and the patrol photos it judges (patrol_judge.py)."""
import io
import json
import time

import pytest
from PIL import Image

from amr_cockpit import judge as jd
from amr_cockpit import patrol_judge as pj
from amr_cockpit import protocol as P
from amr_cockpit.asks import Asks
from amr_cockpit.models import Models


def jpg(grey: int = 120) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (320, 180), (grey,) * 3).save(buf, "JPEG")
    return buf.getvalue()


@pytest.fixture
def model(tmp_path, monkeypatch):
    """A judge whose model answers `says(prompt, images)`: a dict or a text; None: it does not answer."""
    class It:
        says = staticmethod(lambda prompt, images: {"answer": "no", "note": ""})
        prompts: list = []
    it = It()
    it.prompts = []
    it.models = Models(tmp_path, None, judge={"url": "http://192.0.2.9:11434/v1", "model": "looker"})
    it.judge = jd.Judge(lambda: it.models, lambda: "zh-TW")

    def chat(m, system, prompt, images=None, timeout=0):
        it.prompts.append(prompt)
        it.extra = m.extra
        got = it.says(prompt, images or [])
        if got is None:
            raise OSError("no route")
        return got if isinstance(got, str) else json.dumps(got, ensure_ascii=False)
    monkeypatch.setattr(jd, "chat", chat)
    yield it
    it.judge.close()


def test_with_a_model_set_no_agent_is_asked_and_with_none_agents_are(model):
    out = []
    asks = Asks(out.append, model.judge)
    asks.agents(+1)
    model.says = lambda p, i: 'So: {"answer": "yes", "confidence": 0.9, "note": "flames"} there.'
    got = asks.ask("sentry", "Is there smoke?", jpg(), "front")
    assert (got.answer, got.note, got.by) == ("yes", "flames", "looker") and not out
    assert model.extra["reasoning_effort"] == "none"  # Ollama's models that think do not, unless told to
    assert "Is there smoke?" in model.prompts[0] and "Traditional Chinese" in model.prompts[0]
    model.says = lambda p, i: "nothing of the kind"
    assert asks.ask("sentry", "Is there smoke?", jpg(), "front") is None
    model.models.saved = {"judge": {"model": ""}}
    assert asks.answerable and not asks.own
    asks.ask("sentry", "Is there smoke?", jpg(), "front", timeout=0.01)
    assert len(out) == 1


def test_a_model_that_does_not_answer_is_left_alone_until_it_does(model, monkeypatch):
    monkeypatch.setattr(jd, "RETRY_S", 0.1)
    model.says = lambda p, i: None
    asks = Asks(lambda m: None, model.judge)
    for _ in range(jd.DOWN_AFTER):
        assert asks.answerable and asks.ask("sentry", "?", jpg(), "front") is None
    assert not asks.answerable and asks.own and model.judge.down_since is not None
    model.says = lambda p, i: {"ok": True}
    t0 = time.time()
    while not asks.answerable and time.time() - t0 < 5:
        time.sleep(0.02)
    assert asks.answerable and model.judge.down_since is None


def test_things_a_stop_asks_for_one_by_one():
    assert pj.things_asked("走道上有沒有掉落物、擋路的東西或倒地的人") == ["掉落物", "擋路的東西", "倒地的人"]
    assert pj.things_asked("會議室地上有沒有東西、有沒有人") == ["會議室地上的東西", "人"]
    assert pj.things_asked("門有沒有關") == ["門有沒有關"]
    assert pj.things_asked("Check: the door, a leak or cables on the floor") == ["the door", "a leak", "cables on the floor"]
    assert pj.things_asked("Is the door shut and locked?") == ["Is the door shut and locked"]
    assert pj.things_asked("ドアの開閉、床の落とし物") == ["ドアの開閉", "床の落とし物"]
    assert "3 entries" in pj.listed("走道上有沒有掉落物、擋路的東西或倒地的人") and pj.listed("門有沒有關") == "門有沒有關"


EVENTS = [P.PatrolEventType(id=i, severity=s, live=live, builtin=True) for i, s, live in (
    ("person_down", "high", True), ("smoke_fire", "high", True), ("new_object", "medium", False), ("door_open", "medium", False), ("after_hours", "medium", False))]
FINE = {"answers": ["地上：沒有東西"], "people": 0, "smoke_or_flames": False, "on_the_walkway": [], "door": "none", "verdict": "normal", "reason": "一切正常", "severity": "low"}


def test_a_photo_becomes_a_verdict_with_the_event_it_matches(model):
    looks = pj.Looks(model.judge)

    def judged(focus="走道", lying=False, events=EVENTS, **doc):
        model.says = lambda p, i: {"lying": lying} if p == pj.LYING else FINE | doc
        return looks.photo(jpg(), focus, events)
    assert judged() == pj.Verdict("normal", None, "地上：沒有東西。一切正常")
    assert judged(on_the_walkway=["紙箱"]).verdict == "normal"  # it says itself that it does not matter
    v = judged(on_the_walkway=["紙箱"], verdict="abnormal")
    assert (v.event, v.severity) == ("new_object", "medium")
    assert judged(smoke_or_flames=True).event == "smoke_fire"  # counts whatever it makes of it
    assert judged(door="open").verdict == "normal" and judged(door="open", focus="門有沒有關").event == "door_open"
    assert judged(people=1).event == "after_hours" and judged(people=1, events=EVENTS[:4]).verdict == "normal"
    v = judged(people=1, lying=True)
    assert v.event == "person_down" and v.note.startswith("有人倒在地上")
    own = P.PatrolEventType(id="leak", name="漏水", look_for="地上有水", severity="low")
    model.says = lambda p, i: {"yes": True} if "地上有水" in p else FINE
    assert looks.photo(jpg(), "走道", [own]).event == "leak"
    model.says = lambda p, i: {"summary": "?"}
    assert looks.photo(jpg(), "走道", EVENTS) is None


def test_a_change_is_judged_beside_the_earlier_photo_and_the_dark_shows_nothing(model):
    looks = pj.Looks(model.judge)
    model.says = lambda p, i: {"clear": True, "changed": True, "matters": True, "what": "多了紙箱", "event": "new_object", "severity": "high"}
    assert looks.change(jpg(), jpg(), EVENTS, box=(10, 10, 60, 60)) == pj.Verdict("abnormal", "high", "多了紙箱", "new_object")
    assert "red box" in model.prompts[-1]
    model.says = lambda p, i: {"clear": True, "flames": True, "changed": True, "matters": True, "what": "有火", "event": "new_object", "severity": "low"}
    assert looks.change(jpg(), jpg(), EVENTS) == pj.Verdict("abnormal", "high", "有火", "smoke_fire")
    model.says = lambda p, i: {"clear": True, "changed": True, "matters": False, "what": "椅子移動"}
    assert looks.change(jpg(), jpg(), EVENTS) == pj.Verdict("normal", None, "日常變動：椅子移動")
    assert looks.change(jpg(), jpg(3), EVENTS).verdict == "unclear"


def run_of(model, cameras=("front",), stored=lambda run, name: jpg()):
    wrote = []
    p = pj.PatrolJudge(model.judge, raw=lambda run, name: jpg(), stored=stored, annotate=lambda run, a: wrote.append(a))
    stop = P.PatrolEventStop(id="s1", name="走道", note="走道上有沒有掉落物", x=0, y=0, cameras=list(cameras))

    def send(event, **kw):
        e = P.PatrolEventMsg(seq=1, event=event, at=0, run="r1", route="a", **kw)
        p.handle(e, jpg() if event in ("photo", "finding") else None)
    send("started", stops=[stop], events=EVENTS)
    return p, stop, send, wrote


def test_a_stops_photos_are_one_verdict_and_one_like_before_is_no_alarm(model):
    _, stop, send, wrote = run_of(model, cameras=("front", "back"))
    model.says = lambda p, i: FINE
    send("arrived", stop=stop)
    send("photo", stop=stop, camera="front", photo="a.jpg", purpose="stop")
    assert not wrote
    model.says = lambda p, i: FINE | {"on_the_walkway": ["紙箱"], "verdict": "abnormal", "reason": "有紙箱"}
    send("photo", stop=stop, camera="back", photo="b.jpg", purpose="stop")
    assert [(a.target, a.verdict, a.event, a.by) for a in wrote] == [("s1", "abnormal", "new_object", "cockpit")]
    _, stop, send, wrote = run_of(model)
    model.says = lambda p, i: {"changed": False, "what": ""} if "earlier round" in p else FINE | {"on_the_walkway": ["紙箱"], "verdict": "abnormal"}
    send("photo", stop=stop, camera="front", photo="a.jpg", purpose="stop", ref_run="r0", ref_photo="a.jpg")
    assert wrote[0].verdict == "normal" and wrote[0].note.startswith("和之前同一站")


def test_a_stops_photo_beside_an_earlier_rounds_shows_what_is_new_and_only_goes_into_the_record(model):
    p, stop, send, wrote = run_of(model)
    saw = []
    p.saw = lambda run, s: saw.append((run, s))
    thing = {"name": "紙箱", "what": "new", "box_2d": [500, 400, 600, 600]}
    answers = {}

    def says(prompt, images):
        if "floor_before" in prompt:
            return {"items": [thing, {"name": "?", "what": "moved", "box_2d": [0, 0, 9, 9]}, {"name": "x", "what": "gone", "box_2d": None}]}
        if "Where in this photo" in prompt:
            return {"box_2d": [250, 250, 750, 750]}
        if "earlier" in prompt and "red box" in prompt:
            return answers["second"]
        return FINE
    model.says = says
    answers["second"] = {"clear": True, "changed": True, "matters": True, "what": "地上多了紙箱", "event": "new_object", "severity": "medium"}

    def photo():
        send("photo", stop=stop, camera="front", photo="01-stop-front.jpg", purpose="stop", ref_run="r0", ref_photo="01-stop-front.jpg")
        assert p.busy
        what, args = p.todo.get_nowait()
        what(*args)
        p.left = 0
    photo()
    run, s = saw[0]
    assert run == "r1" and (s.id, s.stop, s.ref_run, s.matters, s.note, s.said) == ("01-stop-front", "s1", "r0", True, "地上多了紙箱", None)
    assert [(t.name, t.what) for t in s.things] == [("紙箱", "new")]
    x0, y0, x1, y1 = s.things[0].box  # in the cut round it (0.25 to 0.75 across), its middle half
    assert (x0, y0, x1, y1) == pytest.approx((0.375, 0.4625, 0.625, 0.6375), abs=0.01)
    assert [(a.target, a.verdict) for a in wrote] == [("s1", "normal")]  # nobody is told
    answers["second"] = {"clear": True, "changed": False, "what": "沒有變化"}  # looked at again: nothing there
    photo()
    assert len(saw) == 1


def test_a_run_nobody_answers_for_says_so_and_never_that_all_is_well(model):
    _, stop, send, wrote = run_of(model)
    model.says = lambda p, i: None
    send("photo", stop=stop, camera="front", photo="a.jpg", purpose="stop")
    send("ended", outcome="completed")
    assert [(a.target, a.verdict, a.note) for a in wrote] == [("s1", "unclear", "AI 沒有回答")]


def test_a_patrol_in_the_cockpit_is_judged_by_its_own_model(tmp_path, monkeypatch, model):
    from amr_cockpit.adapters.mock import MockAdapter
    from amr_cockpit.config import Config
    from amr_cockpit.server import Cockpit
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web"), MockAdapter())
    try:
        ck.models.saved = {"judge": {"url": "http://192.0.2.9:11434/v1", "model": "looker"}}
        wrote = []
        ck.patrol_judge.annotate = lambda run, a: wrote.append((run, a.target, a.verdict))
        ck.patrol_judge.raw = lambda run, name: jpg()
        model.says = lambda p, i: FINE
        stop = P.PatrolEventStop(id="s1", name="走道", x=0, y=0, cameras=["front"])
        ck.events.add(event="started", at=0, run="r1", route="a", stops=[stop], events=EVENTS)
        ck.events.add(event="photo", at=0, run="r1", route="a", stop=stop, camera="front", photo="a.jpg", purpose="stop")
        t0 = time.time()
        while not wrote and time.time() - t0 < 5:
            time.sleep(0.02)
        assert wrote == [("r1", "s1", "normal")]
    finally:
        ck.close()


def test_somebody_says_what_the_photos_showed(tmp_path):
    from fastapi.testclient import TestClient
    from amr_cockpit.adapters.mock import MockAdapter
    from amr_cockpit.config import Config
    from amr_cockpit.server import Cockpit, create_app
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok"), MockAdapter())
    ck.patrol_store.save_run(P.PatrolRun(id="r1", route="a", name="Night", trial=False, trigger="schedule", started=1, outcome="completed"))
    box = P.PatrolSeenThing(name="紙箱", what="new", box=(0.1, 0.1, 0.2, 0.2))
    ck._saw("r1", P.PatrolSeen(id="s", stop="s1", camera="front", photo="a.jpg", ref_run="r0", ref_photo="a.jpg", at=1, things=[box], matters=True, note="x"))
    with TestClient(create_app(ck), client=("127.0.0.1", 5000)) as c:
        r = c.post("/api/patrol/runs/r1/seen/s", json={"said": "normal"})
        assert r.status_code == 200 and r.json()["seen"][0]["said"] == "normal"
        assert c.post("/api/patrol/runs/r1/seen/none", json={"said": "real"}).status_code == 404
    assert ck.patrol_store.run("r1").seen[0].said == "normal"
