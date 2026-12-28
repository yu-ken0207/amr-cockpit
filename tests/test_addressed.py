"""Whether what a listening page heard was said to the robot (addressed.py): the rules, and what becomes of each answer."""
import io
import time
from types import SimpleNamespace
import wave

import pytest
from fastapi.testclient import TestClient

from amr_cockpit import addressed as A
from amr_cockpit import commands, hearing
from amr_cockpit import models as M
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit, create_app
from test_assistant import Robot, Scripted, plan, until

ZH = "機器人"
RUNNING = P.AssistantLive(goal="去印表機", steps=[P.AssistantStep(do="goto", name="印表機")], at=0, state="running")
PROPOSED = RUNNING.model_copy(update={"state": "proposed"})


def rule(text, **now):
    return A.by_rule(text, A.Situation(name=ZH, **now))


@pytest.mark.parametrize("text", ["停", "停！", "停下", "停下來。", "停下来", "停止", "別動", "不要動！", "停停停", "機器人停", "機器人，停下來！", "停下來，機器人", "雞器人停下來", "快停", "先停一下",
                                  "欸停停", "先結束任務", "結束任務", "取消任務吧", "機器人先結束", "暫停", "站住", "叫它停", "聽", "廷下來", "Stop.", "stop stop", "Stop it!", "Robot, stop", "please stop now", "Don't move", "止まれ", "止まってください", "ストップ！"])
def test_nothing_but_a_stop_word_stops_name_or_not(text):
    assert A.is_stop(text, ZH if "obot" not in text else "robot") and (rule(text) == "stop" or "obot" in text)
    assert "obot" in text or rule(text, own="請停下來") == "stop"  # also while it speaks itself: better one too many


@pytest.mark.parametrize("text", ["把計時器停掉", "停車場在哪", "停電了", "不要停", "聽說他走了", "結束了", "會議結束了", "結束後回充電座", "聽得到嗎", "他停在門口", "會議停開一次", "stop by the printer", "nonstop", "", "機器人"])
def test_a_sentence_with_a_stop_word_in_it_is_no_stop(text):
    assert not A.is_stop(text, ZH)


@pytest.mark.parametrize("text,waits", [("等一下", True), ("機器人，等一下！", True), ("等等等等", True), ("先等一下啦", True), ("Wait!", True), ("等一下去吃飯", False),
                                        ("你等一下要不要一起去", False), ("等等見", False)])
def test_wait_and_nothing_else_is_a_wait(text, waits):
    assert A.is_wait(text, ZH) is waits and not A.is_stop(text, ZH) and (rule(text) == "wait") is waits


def test_what_nobody_called_it_for_is_let_go_without_a_model():
    assert rule("那個報表寄了嗎") == "nothing" and rule("") == rule("。") == "nothing"
    assert rule("去會議室", called_s=5) is None and rule("去會議室", live=RUNNING) is None  # for the model to say
    assert rule("機器人去會議室") is None and rule("機器仁去會議室") is None
    assert [rule(t) for t in ("機器人", "嘿，機器人！", "機器人啊")] == ["called"] * 3 and rule("機器仁") is None
    assert rule("去會議室", live=PROPOSED) == "nothing"  # a plan on the page is no task running


def test_a_nod_is_for_it_only_when_it_waits_and_was_called():
    assert rule("好", called_s=5) == rule("對啊", live=RUNNING) == "nothing"
    assert rule("好", called_s=5, live=PROPOSED) == "ask"
    assert rule("好", live=RUNNING.model_copy(update={"change": "也去會議室"})) == "ask"
    assert rule("機器人，開始", live=PROPOSED) == "order" and rule("機器人，開始") is None


def test_its_own_voice_is_no_command():
    own = "您好，現在是下班時間，巡邏機器人正在巡視。"
    assert rule("巡邏機器人正在巡視", own=own) == rule("你好現在是下班時間", own=own) == "nothing"
    assert rule("機器人去會議室", own=own) is None
    ears = A.Overhearing(models(), lambda: RUNNING, list)
    ears.speaking(lambda text: None)(own)
    t = time.monotonic()
    assert ears.own_voice(t + 1, t + 2) == own and ears.own_voice(t - 5, t - 2) == ears.own_voice(t + 60, t + 61) == ""


def test_a_name_inside_a_sentence_is_talk_of_it():
    assert A.talked_of("叫機器人去印表機就好了", ZH) and A.talked_of("你跟機器人說去門口", ZH)
    assert not any(A.talked_of(t, ZH) for t in ("機器人去門口", "欸機器人去門口", "可以請機器人去門口嗎", "去門口，機器人", "去門口"))
    assert A.without_call("機器人，開始", ZH) == "開始" and A.without_call("機器人的燈關掉", ZH) == "機器人的燈關掉"
    assert A.without_call("Robot, go home", "robot") == "go home" and A.without_call(ZH, ZH) == ZH


def models(url="http://192.0.2.1:9/v1"):
    class Quick:
        def job(self, name):
            assert name == "listen"
            return M.Model(url, "small")

        def limits(self):
            return P.AssistantLimits(call_name=self.name)
        name = ""
        listening = staticmethod(lambda: None)
    return Quick()


def test_each_answer_of_the_model_has_its_outcome(monkeypatch):
    said, asked = {}, []

    def chat(m, system, user, timeout):
        asked.append(user)
        if isinstance(said["to"], Exception):
            raise said["to"]
        return said["to"]
    monkeypatch.setattr(A, "chat", chat)
    ms = models()
    ears, t = A.Overhearing(ms, lambda: None, lambda: ["印表機"]), time.monotonic()

    def hear(text, to, at=t, page="p1"):
        said["to"] = f'{{"to": "{to}"}}' if isinstance(to, str) else to
        got = ears.judge(page, text, "zh-TW", at, at + 1)
        return got.outcome, got.text, got.about
    assert hear("機器人昨天壞了", "people") == ("nothing", "", False)
    assert hear("去會議室", "order") == ("nothing", "", False)  # talk about it did not call it
    assert hear("機器人，去印表機", "order") == ("said", "去印表機", False)
    assert "印表機" in asked[-1] and "It is in the sentence" in asked[-1]
    assert hear("再去會議室", "order", t + 15) == ("said", "再去會議室", False)
    assert hear("再去會議室", "order", t + 15, "p2") == hear("再去會議室", "order", t + 30) == ("nothing", "", False)  # another page; too late
    assert hear("機器人去印表機了嗎", "about") == ("said", "機器人去印表機了嗎", True)
    assert hear("機器人去印表機", "unsure")[0] == hear("機器人去印表機", "nonsense")[0] == hear("機器人去印表機", M.ModelFailed("x"))[0] == "ask"
    assert hear("叫機器人去印表機", "order")[0] == "ask"
    ears.speaking(lambda text: None)("到了")
    assert hear("機器人去印表機", "order", time.monotonic())[0] == "ask"  # while it speaks itself nothing is sure
    ms.name = "小白"
    assert hear("機器人去印表機", "order", t + 90)[0] == "nothing"
    assert hear("小白去印表機", "order", t + 90)[:2] == ("said", "去印表機")
    asked.clear()
    cloud = A.Overhearing(models(M.CLI), lambda: None, list)
    assert cloud.judge("p1", "機器人去印表機", "zh-TW", t, t).outcome == "ask" and not asked  # talk goes to no cloud


def test_the_listening_model_is_plannings_fallback_unless_set(tmp_path):
    ms = M.Models(tmp_path, M.Model("http://192.0.2.1:9/v1", "big", extra={"reasoning_effort": "none"}, fallback="small"))
    assert (ms.job("listen").model, ms.job("listen").fallback, ms.job("listen").extra) == ("small", "", {"reasoning_effort": "none"})
    doc = ms.settings()
    doc.listen.model, doc.limits.call_name = "tiny", "小白"
    ms.save(doc)
    assert ms.job("listen").model == "tiny" and A.Overhearing(ms, lambda: None, list).name("en") == "小白"


# ---------- in the cockpit ----------
def wav(seconds=1.0):
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1), f.setsampwidth(2), f.setframerate(16000)
        f.writeframes(b"\0\0" * int(16000 * seconds))
    return out.getvalue()


class Ears:
    parts: list = []
    warm_ups = 0

    def warm(self):
        self.warm_ups += 1

    def overhear(self, audio, lang, name):
        if self.parts is None:
            raise ValueError("會議室的祕密")
        return self.parts


@pytest.fixture
def ck(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path), MockAdapter())
    ck.start()
    assert until(lambda: ck.map is not None and any(p.id == "printer" for p in ck.places) and ck.robot.get("status")[1] is not None)
    yield ck
    ck.close()


def test_a_page_hears_and_what_is_not_for_the_robot_leaves_no_trace(ck, monkeypatch, capsys):
    ck.ears = Ears()
    ck.models.base["plan"] = {"url": "http://192.0.2.1:9/v1", "model": "small"}
    said = []
    monkeypatch.setattr(A, "chat", lambda *a, **k: '{"to": "people"}')
    monkeypatch.setattr(commands, "stop_said", lambda ck, page, lang: said.append((page, lang)))
    with TestClient(create_app(ck), client=("127.0.0.1", 5000)) as c, c.websocket_connect("/ws") as ws:
        me = ws.receive_json()["you"]

        def post(audio=wav(), page=me):
            return c.post("/api/assistant/overhear", params={"page": page, "lang": "zh-TW"}, content=audio)
        assert post(b"").json() == {"outcome": "nothing", "text": "", "about": False, "name": ZH} and ck.ears.warm_ups == 1
        assert post(page="other").status_code == 409  # no page of this cockpit's
        ck.ears.parts = [("機器人昨天壞了", 0.1)]
        assert post().json() == {"outcome": "nothing", "text": "", "about": False, "name": ""}
        ck.ears.parts = [("停下來", 0.9)]  # hardly speech, but a stop
        assert post().json()["outcome"] == "stop" and said == [(me, "zh-TW")]
        ck.ears.parts = [("機器人去印表機", 0.9)]
        assert post().json()["outcome"] == "nothing"
        ck.ears.parts = None
        assert post().status_code == 422
    kept = "".join(f.read_text(errors="ignore") for f in ck.cfg.data_dir.rglob("*") if f.is_file() and f.suffix in (".json", ".jsonl"))
    out = capsys.readouterr().out + kept
    assert "昨天壞了" not in out and "祕密" not in out and "overhear" not in kept


def test_a_spoken_stop_ends_the_task_and_is_kept_as_one_typed(ck):
    halted, cancel = [], ck.robot.cancel
    ck.robot.cancel = lambda: halted.append(1) or cancel()
    commands.stop_said(ck, "p1", "zh-TW")
    assert halted and ck.assistant.chats.listing() == []  # nothing ran: nothing kept
    robot = Robot(slow={"goto"})
    robot.let_go, robot.robot_now = lambda *a: None, lambda: "on its dock"
    ck.assistant.do, ck.assistant.models = robot, Scripted()
    ck.audit.page("p1", "ann", "operator", "192.0.2.5", "")
    ck.handle("p1", P.AssistantCommandMsg(t="assistant_command", name="go", arg="printer"))
    assert until(lambda: robot.done == ["goto"])
    commands.stop_said(ck, "p1", "en")
    assert until(lambda: ck.assistant.live.state == "stopped") and ck.assistant.live.turns[-1].text == "Stopped."
    assert any(e.what == "assistant_command" and "spoken" in e.detail for e in ck.audit.entries(time.time() - 60, time.time() + 60))


def test_a_spoken_stop_pauses_a_patrol_and_the_sentry_and_ends_neither(ck, monkeypatch):
    called = []
    for mode in ("patrol", "sentry"):
        m = getattr(ck, mode)
        monkeypatch.setattr(m, "live", SimpleNamespace(phase="walking"))
        monkeypatch.setattr(m, "pause", lambda why, mode=mode, **k: called.append((mode, why)))
        monkeypatch.setattr(m, "end" if mode == "patrol" else "stop", lambda mode=mode: called.append((mode, "ended")))
    commands.stop_said(ck, "p1", "zh-TW")
    assert called == [("patrol", "patrol_driver"), ("sentry", "someone")]
    called.clear()
    assert commands.stop(ck, "p1") and called == [("patrol", "ended"), ("sentry", "ended")]  # /stop, typed


def test_wait_stops_a_task_at_once_and_does_not_end_it(ck):
    assert not commands.wait_said(ck, "p1", "zh-TW", "等一下") and ck.assistant.chats.listing() == []  # nothing runs: people's talk
    robot = Robot(slow={"goto"})
    robot.let_go, robot.robot_now = lambda *a: None, lambda: "on its dock"
    ck.assistant.do, ck.assistant.models = robot, Scripted([plan([{"do": "goto", "place": "printer"}])])
    ck.assistant.say("p1", "ann", "Go to the printer", "en")
    assert until(lambda: ck.assistant.live.state == "proposed")
    ck.assistant.start("p1", "ann")
    assert until(lambda: robot.done == ["goto"])
    assert commands.wait_said(ck, "p1", "zh-TW", "等一下")
    assert until(lambda: ck.assistant.live.phase == "held") and robot.done == ["goto"] and ck.assistant.live.state == "running"
    assert rule("繼續", live=ck.assistant.live) == "order" and rule("繼續", live=RUNNING) is None


def test_wait_pauses_a_patrol(ck, monkeypatch):
    called = []
    monkeypatch.setattr(ck.patrol, "live", SimpleNamespace(phase="driving"))
    monkeypatch.setattr(ck.patrol, "pause", called.append)
    assert commands.wait_said(ck, "p1", "zh-TW", "等一下") and called == ["patrol_driver"]


def test_a_question_about_it_is_answered_and_never_acted_upon(ck):
    robot = Robot(slow={"goto"})
    robot.let_go, robot.robot_now = lambda *a: None, lambda: "on its dock"
    going = plan([{"do": "goto", "place": "printer"}])
    ck.assistant.do, ck.assistant.models = robot, Scripted([going, plan([], "Not yet."), going, going, plan([], "On my way.")])
    a = ck.assistant

    def ask(about=True):
        assert a.say("p1", "ann", "Has the robot been to the printer?", "en", about=about) is None
    ask()
    assert until(lambda: a.live.state == "idle" and a.live.turns[-1].text.startswith("I cannot tell")) and not a.live.steps
    ask()
    assert until(lambda: a.live.turns[-1].text == "Not yet.")
    ask(about=False)
    assert until(lambda: a.live.state == "proposed")
    ck.teleop.take("p1")
    assert a.start("p1", "ann") is None and until(lambda: robot.done == ["goto"])
    ask()  # the task goes on
    assert until(lambda: a.live.turns[-1].text.startswith("I cannot tell")) and a.live.state == "running"
    ask()
    assert until(lambda: a.live.turns[-1].text == "On my way.") and a.live.state == "running" and robot.done == ["goto"]
    a.stop()


def test_overheard_sound_goes_through_whisper_with_a_shorter_window(tmp_path):
    ears, asked = hearing.Ears(tmp_path), []

    class Part:
        def __init__(self, text, silent):
            self.text, self.no_speech_prob = text, silent

    class Whisper:
        frames = None

        def transcribe(self, sound, **how):
            asked.append((self.frames, how["hotwords"]))
            return [Part("去印表機。", 0.1), Part("請用繁體字。", 0.5)], None
    ears._model = Whisper()
    pytest.importorskip("av")
    assert ears.overhear(wav(2), "zh-TW", ZH) == [("去印表機。", 0.1)] and ears.overhear(wav(9), "zh-TW", ZH)
    assert asked == [(1000, ZH), (1300, ZH)] and ears._model.frames is None


def test_a_drive_that_does_not_get_there_brings_a_photo_of_what_is_ahead(ck, monkeypatch):
    do = ck.assistant.do
    got = {"reason": "stuck"}
    monkeypatch.setattr(do, "_wait_route", lambda stopped, note: P.StepReport(result="failed", reason=got["reason"]))
    rep = do._way("20260101-000000", lambda: False, "went")
    assert rep.photo and (do.photos / "20260101-000000" / rep.photo).is_file()
    got["reason"] = "taken_over"
    assert do._way("20260101-000000", lambda: False, "went").photo is None
