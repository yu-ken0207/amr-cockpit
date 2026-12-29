"""The assistant's conversations (chats.py): kept, found again and told to the models; automatic start; what it is asked to
remember; commands people make (docs/assistant.md, Conversations)."""
import io
import json
import threading
import time
import zipfile

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from test_assistant import CTX, Robot, Scripted, jpeg, plan, receive, until

from amr_cockpit import assistant as A
from amr_cockpit import chats as C
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit, create_app

GO = plan([{"do": "goto", "place": "desk"}], "Going to the desk.")
SAY = plan([], "Hello.")


def make(models, robot, tmp_path, **more):
    a = A.Assistant(models, robot, lambda: CTX, tmp_path, A.Limits(answer_s=more.pop("answer_s", 60)), **more)
    a.go = lambda page: a.start(page, "") is None
    return a


def say(a, text, chat="", page="p1", **more):
    chat = chat or a.chats.pick()
    assert a.say(page, "ann", text, "en", chat, **more) is None
    assert until(lambda: a.live.state != "planning" and not a.live.asides)
    return chat


def texts(a, chat):
    return [t.text for t in a.chats.get(chat).turns]


def test_a_conversation_is_kept_and_read_again(tmp_path):
    a = make(Scripted([SAY, GO]), Robot(), tmp_path)
    cid = say(a, "hello")
    assert say(a, "go to the desk") == cid  # the one going on
    assert a.live.state == "proposed"
    again = C.Chats(tmp_path)
    c = again.get(cid)
    assert c.title == "go to the desk" and [t.text for t in c.turns] == ["hello", "Hello.", "go to the desk", "Going to the desk."]
    assert c.turns[-1].plan.state == "stopped" and c.turns[-1].plan.why == "restarted"  # nothing carries on after a restart
    assert make(Scripted(), Robot(), tmp_path).live is None


def test_a_quiet_one_is_left_and_a_chosen_one_goes_on(tmp_path):
    chats = C.Chats(tmp_path)
    old = chats.new()
    chats.add(old, P.AssistantTurn(at=time.time() - C.NEW_AFTER_S - 5, who="person", text="yesterday's"))
    assert chats.now() == "" and chats.pick(old, opened=True) == old
    new = chats.pick(old)
    assert new != old
    chats.add(new, P.AssistantTurn(at=time.time(), who="person", text="printer paper"))
    assert chats.pick() == new and chats.pick(C.NEW) != new
    chats.update(old, pinned=True)
    assert [c.id for c in chats.listing()] == [old, new]
    assert [(c.id, c.found) for c in chats.listing("PAPER")] == [(new, "")]  # in its title
    chats.update(new, title="Office")
    assert [(c.id, c.found) for c in chats.listing("paper")] == [(new, "printer paper")]
    chats.update(new, deleted=time.time())
    assert chats.get(new) is None and [c.id for c in chats.listing()] == [old]
    chats.update(new, deleted=0.0)
    assert chats.get(new) is not None
    chats.prune(time.time() + (C.KEEP_DAYS + 1) * 86400)
    assert chats.get(new) is None and chats.get(old) is not None and len(list(chats.dir.glob("*.json"))) == 1  # pinned


def test_the_whole_conversation_goes_with_a_sentence_and_a_long_one_is_summed_up(tmp_path):
    models = Scripted([SAY] * 40, [json.dumps({"summary": "They like the desk."})])
    a = make(models, Robot(), tmp_path)
    cid = say(a, "my first sentence")
    for i in range(7):
        say(a, f"sentence {i}", cid)
    assert "my first sentence" in models.asked[-1][2] and "They say now: sentence 6" in models.asked[-1][2]
    assert models.asked[-1][2].count("sentence 6") == 1
    for i in range(8):
        say(a, f"long {i} " + "x" * 300, cid)
        a.chats.change(cid, a.chats.get(cid).turns[-1].id, text="y" * 300)
    say(a, "and", cid)
    assert until(lambda: a.chats.get(cid).summary == "They like the desk.")
    say(a, "now", cid)
    told = models.asked[-1][2]
    assert "summed up: They like the desk." in told and "my first sentence" not in told and "they: and" in told
    assert len(a.chats.get(cid).turns) == 36  # all of it can still be read


def test_said_another_way(tmp_path):
    models = Scripted([SAY, GO, GO])
    robot = Robot(slow={"goto"})
    a = make(models, robot, tmp_path)
    cid = say(a, "hello")
    say(a, "go", cid)
    assert a.start("p1", "ann") is None and until(lambda: robot.done == ["goto"])
    line = C.last_said(a.chats.get(cid).turns)
    a.say("p1", "ann", "go to the desk", "en", cid, replaces=line)  # while it runs: that plan ends, a new one is made
    assert until(lambda: a.live.state == "proposed" and a.live.goal == "go to the desk")
    turns = a.chats.get(cid).turns
    assert [t.text for t in turns if t.replaced] == ["go", "Going to the desk."] and turns[3].plan.why == "replaced"
    assert "they: go\n" not in models.asked[-1][2] and "they: hello" in models.asked[-1][2]


def test_a_task_keeps_its_conversation_while_another_one_is_used(tmp_path):
    models = Scripted([GO, SAY, GO])
    a = make(models, robot := Robot(slow={"goto"}), tmp_path)
    one = say(a, "to the desk")
    a.start("p1", "ann")
    assert until(lambda: robot.done == ["goto"])
    two = say(a, "what can you do?", C.NEW and a.chats.pick(C.NEW))
    assert until(lambda: len(texts(a, two)) == 2) and texts(a, two)[1] == "Hello." and a.live.state == "running" and a.live.chat == one
    say(a, "go", two)
    assert until(lambda: len(texts(a, two)) == 4) and "“to the desk”" in texts(a, two)[-1] and robot.done == ["goto"]
    assert {c.id: c.tag for c in a.chats.listing(live=a.live)}[one] == "running"
    a.stop()
    assert until(lambda: a.live.state == "stopped") and a.chats.get(one).turns[1].plan.state == "stopped"


def test_automatic_starts_by_itself_but_not_what_goes_on_alone(tmp_path):
    told = []
    a = make(Scripted([GO, GO, plan([{"do": "sentry"}]), GO]), robot := Robot(), tmp_path, tell=lambda *x: told.append(x))
    a.context = lambda: CTX | {"dos": [*CTX["dos"], "sentry"]}
    cid = a.chats.pick()
    a.auto("p1", cid, True)
    say(a, "go", cid, page="p2")  # somebody else's page: by Start
    time.sleep(0.3)
    assert a.live.state == "proposed" and robot.done == []
    a.say("p1", "ann", "to the desk", "en", cid)
    assert until(lambda: a.live.state == "done") and robot.done == ["goto"]
    assert until(a._over.is_set) and told == []  # nobody looks, and nobody is told
    say(a, "be the sentry", cid)
    time.sleep(0.3)
    assert a.live.state == "proposed" and robot.done == ["goto"]
    a.view("p1", a.chats.new())  # another conversation opened: Start each time again
    a.say("p1", "ann", "ok", "en", cid)  # not by a word either: planned as a sentence
    time.sleep(0.3)
    assert a.live.state == "proposed" and robot.done == ["goto"]


class Pausing(Robot):
    def __call__(self, page, step, stopped, task):
        time.sleep(0.4)
        return super().__call__(page, step, stopped, task)


def test_an_automatic_task_stays_so_when_its_page_goes(tmp_path):
    told = []
    look = plan([{"do": "look", "question": "Is it open?"}])
    a = make(Scripted([look], [plan([{"do": "goto", "place": "desk"}], "It is open, on to the desk.")]), robot := Pausing({"look": P.StepReport(result="ok", note="open", found="open", new=True)}), tmp_path, tell=lambda *x: told.append(x))
    cid = a.chats.pick()
    a.auto("p1", cid, True)
    a.say("p1", "ann", "look, then see", "en", cid)
    assert until(lambda: a.live.state == "running") and a.runs_for("p1") and not a.runs_for("p2")
    a.gone("p1")
    assert until(lambda: a.live.state == "done", 15) and robot.done == ["look", "goto"] and told == []
    assert not a.runs_for("p1")


def test_go_said_while_it_waits_is_start(tmp_path):
    a = make(models := Scripted([SAY, GO]), robot := Robot(), tmp_path)
    cid = say(a, "hello")
    say(a, "to the desk", cid)
    assert a.chats.get(cid).title == "to the desk"  # the first task, not the greeting
    assert a.say("p1", "ann", "出發！", "en", cid) is None
    assert until(lambda: a.live.state == "done") and robot.done == ["goto"] and len(models.asked) == 2
    assert a.chats.get(cid).turns[3].plan.state == "done"


def test_what_nobody_watches_is_told(tmp_path):
    told = []
    ask = plan([{"do": "ask", "question": "Go on?"}])
    a = make(Scripted([GO, GO]), Robot(), tmp_path, tell=lambda *x: told.append(x))
    cid = a.chats.pick()
    say(a, "go", cid)
    a.view("p1", cid)
    a.start("p1", "ann")
    assert until(a._over.is_set) and until(lambda: a.live.state == "done") and told == [] and not a.chats.get(cid).unread
    say(a, "go", cid)
    a.view("p1", "")
    a.start("p1", "ann")
    assert until(lambda: told) and told[0][:3] == ("done", cid, "go") and ask


def test_it_remembers_only_what_it_is_told_to(tmp_path):
    def keep(what):
        return json.dumps({"reply": "Noted.", "steps": [], "remember": what})
    models = Scripted([keep("Rex is the shelf."), keep("They like it quiet."), SAY])
    a = make(models, Robot(), tmp_path)
    cid = say(a, "remember that Rex is the shelf")
    assert [m.text for m in a.memory.all()] == ["Rex is the shelf."] and a.memory.all()[0].by == "ann"
    assert a.chats.get(cid).turns[-1].remember_state == "kept"
    say(a, "it was loud yesterday", cid)
    t = a.chats.get(cid).turns[-1]
    assert t.remember_state == "asked" and len(a.memory.all()) == 1
    assert a.offered_memory(cid, t.id, True, "bob") is None and a.offered_memory(cid, t.id, True, "bob") == "gone"
    say(a, "hello", a.chats.pick(C.NEW))  # another conversation
    assert "Rex is the shelf." in models.asked[-1][1] and "They like it quiet." in models.asked[-1][1]


def test_a_photo_sent_and_one_looked_at_again(tmp_path):
    models = Scripted([GO, plan([{"do": "see_photo", "photo": 1, "question": "What colour?"}])], [json.dumps({"reply": "Red.", "done": True})],
                      [json.dumps({"about": "a red cup"})])
    robot = Robot({"see_photo": P.StepReport(result="ok", note="red", found="What colour? red", new=True)})
    a = make(models, robot, tmp_path)
    (a.photos / "20260101-000000").mkdir(parents=True)
    (a.photos / "20260101-000000" / "01.jpg").write_bytes(jpeg(90))
    cid = say(a, "find this", photo="20260101-000000/01.jpg")
    assert "photo 1. It shows: a red cup" in next(u for j, _, u in models.asked if j == "plan") and a.chats.get(cid).turns[0].about == "a red cup"
    say(a, "what colour was it?", cid)  # nothing moves: no Start
    assert until(lambda: a.live.state == "done") and robot.done == ["see_photo"] and a.live.steps[0].shot == "20260101-000000/01.jpg"
    assert A.checked(plan([{"do": "see_photo", "photo": 3}]), CTX | {"dos": ["see_photo"], "photos": ["x/01.jpg"]}).problem == "bad_answer"
    z = zipfile.ZipFile(io.BytesIO(a.chats.export(cid, a.photos)))
    assert sorted(z.namelist()) == ["conversation.md", "photos/20260101-000000-01.jpg"] and "find this" in z.read("conversation.md").decode()


@pytest.fixture
def ck(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", allow_networks=["127.0.0.0/8"], voice=False), MockAdapter())
    ck.assistant.models = Scripted([SAY] * 5)
    yield ck
    ck.close()


def test_over_the_page(ck):
    http = TestClient(create_app(ck), client=("127.0.0.1", 5000))
    with http.websocket_connect("/ws") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "assistant_say", "text": "hello there", "chat": "new"}))
        cid = receive(ws, lambda m: m["t"] == "result")["chat"]
        assert until(lambda: len(texts(ck.assistant, cid)) == 2)
        ws.send_text(json.dumps({"t": "assistant_view", "chat": cid}))
        ws.send_text(json.dumps({"t": "assistant_mode", "chat": cid, "auto": True}))
        assert receive(ws, lambda m: m["t"] == "result" and m["what"] == "assistant_mode")["ok"] and ck.assistant._auto
    assert until(lambda: not ck.assistant._auto and not ck.assistant.views)  # the page has gone
    assert http.get("/api/assistant/chats").json()["chats"][0]["title"] == "hello there"
    assert http.put(f"/api/assistant/chats/{cid}", json={"title": "Greeting", "pinned": True}).status_code == 200
    got = http.get(f"/api/assistant/chats/{cid}").json()
    assert (got["title"], got["pinned"], len(got["turns"])) == ("Greeting", True, 2)
    assert http.get(f"/api/assistant/chats/{cid}/export").headers["content-type"] == "application/zip"
    assert http.delete(f"/api/assistant/chats/{cid}").status_code == 200 and http.get(f"/api/assistant/chats/{cid}").status_code == 404
    assert http.post(f"/api/assistant/chats/{cid}/restore").status_code == 200 and http.get(f"/api/assistant/chats/{cid}").status_code == 200

    big = io.BytesIO()
    Image.new("RGB", (3000, 2000), (200, 10, 10)).save(big, "PNG")
    photo = http.post("/api/assistant/chats/photo", content=big.getvalue()).json()["photo"]
    assert Image.open(ck.assistant.photos / photo).size == (1600, 1067)
    assert http.post("/api/assistant/chats/photo", content=b"nothing").status_code == 422

    m = http.post("/api/assistant/memory", json={"text": "Rex is the shelf"}).json()
    assert http.put(f"/api/assistant/memory/{m['id']}", json={"text": "Rex is the cart"}).json()["text"] == "Rex is the cart"
    assert http.delete(f"/api/assistant/memory/{m['id']}").status_code == 200 and http.get("/api/assistant/memory").json() == {"items": [], "ways": []}

    s = http.post("/api/assistant/shortcuts", json={"name": "/morning", "text": "check the door"}).json()
    assert s["name"] == "morning"
    for name in ("home", "Morning", "two words"):
        assert http.post("/api/assistant/shortcuts", json={"name": name, "text": "x"}).status_code == 409
    cmd = next(c for c in http.get("/api/assistant/commands").json()["commands"] if c["name"] == "morning")
    assert cmd["own"] and cmd["line"] == "check the door"
    res = ck.handle("p1", P.AssistantCommandMsg(t="assistant_command", name="morning"))
    assert until(lambda: texts(ck.assistant, res.chat)[-2:] == ["check the door", "Hello."])


def test_a_page_closed_leaves_its_plan_the_controls(ck):
    ck.assistant.models, ck.assistant.do, ck.assistant.context = Scripted([GO]), (robot := Hold()), lambda: CTX
    with TestClient(create_app(ck), client=("127.0.0.1", 5000)).websocket_connect("/ws") as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"t": "assistant_say", "text": "to the desk", "chat": "new"}))
        assert until(lambda: ck.assistant.live is not None and ck.assistant.live.state == "proposed")
        ws.send_text(json.dumps({"t": "take"}))
        ws.send_text(json.dumps({"t": "assistant_start"}))
        assert until(lambda: robot.done == ["goto"])
        me = ck.teleop.owner
        assert me and ck.assistant.runs_for(me)
    assert until(lambda: me not in ck.open_pages)
    time.sleep(0.2)
    assert ck.teleop.owner == me  # the next drive of the plan is still allowed
    robot.on.set()
    assert until(lambda: ck.assistant.live.state == "done") and until(lambda: ck.teleop.owner is None)


class Hold(Robot):
    """Its step lasts until told."""

    def __init__(self):
        super().__init__()
        self.on = threading.Event()

    def __call__(self, page, step, stopped, task):
        out = super().__call__(page, step, stopped, task)
        self.on.wait(10)
        return out

    def let_go(self):
        pass


def test_what_changes_from_minute_to_minute_comes_last_in_the_prompt(tmp_path):
    """A model server reads again only from the first difference on."""
    a = make(models := Scripted([SAY, SAY], [json.dumps({"reply": "", "done": True})] * 2), Robot(), tmp_path)
    a.context = lambda: CTX | {"time": "09:00", "now": "battery 80%", "far": {"desk": 1.0}}
    say(a, "hello")
    a.context = lambda: CTX | {"time": "09:41", "now": "battery 60%", "far": {"desk": 4.2}}
    say(a, "hello")
    one, two = (s for j, s, _ in models.asked if j == "plan")
    same = next(i for i, (x, y) in enumerate(zip(one, two)) if x != y)
    assert len(one) - same < 200 and "09:41" in two[same - 5:] and "4.2 m" in two[same:]


def test_what_is_to_be_forgotten_is_gone_and_only_then_it_says_so(tmp_path):
    none = {"steps": [], "reply": "Done, I have forgotten everything."}
    models = Scripted([json.dumps(none | {"forget": [2, 9, "1"]}), json.dumps(none | {"reply": "I remember nothing like it.", "forget": []}), SAY])
    a = make(models, Robot(), tmp_path)
    a.memory.put("Rex is the shelf", "ann")
    a.memory.put("The old place is the printer", "ann")  # the newest is the first
    cid = say(a, "forget what Rex is")
    assert "2. Rex is the shelf" in models.asked[0][1] and [m.text for m in a.memory.all()] == ["The old place is the printer"]
    assert texts(a, cid)[-1] == "Forgotten: Rex is the shelf"
    say(a, "forget about the cat", cid)
    assert texts(a, cid)[-1] == "I remember nothing like it." and len(a.memory.all()) == 1
    say(a, "did anyone leave a bag?", cid)
    assert '"forget"' not in models.asked[-1][1]
