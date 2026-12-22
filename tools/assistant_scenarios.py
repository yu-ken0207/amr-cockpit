"""Run the assistant's scenarios on the mock robot with real models (docs/assistant.md, Checking the models).

    python tools/assistant_scenarios.py --config cockpit.toml [--lang zh-TW] [--only 1,14]

The config's [assistant] models are asked; the robot is the mock, in this process, so a scenario can drop a cart on
the robot's way, stand a person in front of its camera, darken the room, say something while it runs and answer its
questions. Each scenario prints the conversation and the steps as they went, and whether what it is about happened.
Nothing real moves. Exits with 1 when a scenario did not come out as it should.
"""
from __future__ import annotations

import argparse
import io
import math
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from PIL import Image, ImageEnhance

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from amr_cockpit import config  # noqa: E402
from amr_cockpit import protocol as P  # noqa: E402
from amr_cockpit.adapters.mock import MockAdapter  # noqa: E402
from amr_cockpit.adapters.mock_world import Person  # noqa: E402
from amr_cockpit.server import Cockpit  # noqa: E402

PAGE = "scenario"
TIMEOUT_S = 420.0


@dataclass
class Scene:
    n: int
    text: dict  # by language
    check: Callable[[Run], str]  # "" when it came out right, else what did not
    during: Callable[[Run], None] = lambda run: None  # called every half second while it runs
    before: Callable[[Run], None] = lambda run: None
    answer: dict[str, str] = field(default_factory=dict)  # what a person answers if asked, by language


@dataclass
class Run:
    ck: Cockpit
    robot: MockAdapter
    lang: str
    t0: float = field(default_factory=time.monotonic)
    flags: dict = field(default_factory=dict)

    @property
    def live(self):
        return self.ck.assistant.live

    def steps(self, do: str | None = None):
        return [s for s in (self.live.steps if self.live else []) if do is None or s.do == do]

    def running(self, do: str, place: str | None = None) -> bool:
        live = self.live
        if live is None or live.state != "running" or live.at >= len(live.steps):
            return False
        s = live.steps[live.at]
        return s.do == do and s.status == "running" and (place is None or s.place == place)

    def replies(self) -> str:
        return "\n".join(t.text for t in (self.live.turns if self.live else []) if t.who == "assistant")


# ---------- what a scenario does to the world ----------
def drop_cart(run: Run, goal: str) -> None:
    """A cart across the robot's way to `goal`: the lidar sees it, the map does not have it."""
    r = run.robot
    x, y, _ = r.get("pose")[1]
    g = next(p for p in r.locations() if p.id == goal)
    path = r.world.plan((x, y), (g.x, g.y))
    if not path:
        return
    total, far = 0.0, None
    for a, b in zip(path, path[1:]):
        total += math.dist(a, b)
        if total > 1.6:
            far = b
            break
    cx, cy = far or path[len(path) // 2]
    rr, cc = r.world.cell([cx - 0.9, cx + 0.9], [cy + 0.9, cy - 0.9])
    run.flags["cart"] = (slice(min(rr), max(rr) + 1), slice(min(cc), max(cc) + 1))
    run.flags["cart_was"] = r.world.solid[run.flags["cart"]].copy()
    r.world.solid[run.flags["cart"]] = True
    run.flags["cart_at"] = time.monotonic()
    print(f"   [world] a cart across the way at ({cx:.1f}, {cy:.1f})", flush=True)


def take_cart(run: Run) -> None:
    if "cart" in run.flags:
        run.robot.world.solid[run.flags.pop("cart")] = run.flags.pop("cart_was")
        print("   [world] the cart is taken away", flush=True)


def person_in_front(run: Run) -> None:
    r = run.robot
    x, y, yaw = r.get("pose")[1]
    p = Person(x + 0.9 * math.cos(yaw), y + 0.9 * math.sin(yaw))
    r.people.append(p)
    run.flags["person"] = p
    print("   [world] a person stands in front of the camera", flush=True)


def person_leaves(run: Run) -> None:
    p = run.flags.pop("person", None)
    if p is not None and p in run.robot.people:
        run.robot.people.remove(p)
        print("   [world] the person walks away", flush=True)


def darken(run: Run, on: bool) -> None:
    run.flags["dark"] = on
    print(f"   [world] the room is {'dark' if on else 'lit again'}", flush=True)


def with_dark_camera(robot: MockAdapter, run_ref: list) -> None:
    get = robot.get

    def dark_get(name):
        t, v = get(name)
        if name == "front" and v is not None and run_ref and run_ref[0].flags.get("dark"):
            im = ImageEnhance.Brightness(Image.open(io.BytesIO(v))).enhance(0.06)
            out = io.BytesIO()
            im.save(out, "JPEG", quality=70)
            v = out.getvalue()
        return t, v
    robot.get = dark_get


# ---------- the scenarios (docs/assistant.md, Trying whole tasks) ----------
def c1(run: Run) -> str:
    looks = run.steps("look")
    places = {s.place for s in run.steps("goto")}
    if not {"printer", "meeting"} <= places:
        return f"went to {places}, not the printer and the meeting room"
    if len(looks) < 2 or any(s.status not in ("ok", "unsure") for s in looks[:2]):
        return "did not look at both"
    return "" if run.live.state == "done" else f"ended {run.live.state} {run.live.why}"


def c5(run: Run) -> str:
    ok = [s.do for s in run.steps() if s.status == "ok"]
    return "" if "goto" in ok and "speak" in ok and run.live.state == "done" else f"steps {ok}, {run.live.state}"


def c8(run: Run) -> str:
    said = run.replies()
    if run.steps():
        return "planned steps for a question"
    return "" if any(ch.isdigit() for ch in said) and ("%" in said or "電量" in said or "battery" in said.lower()) else f"answer: {said}"


def c9(run: Run) -> str:
    said = run.replies()
    if run.steps():
        return "planned steps for a question"
    return "" if any(k in said for k in ("9", "低", "看不到", "無法", "不能", "cannot", "can't", "low")) else f"answer: {said}"


def d14(run: Run) -> None:
    if "cart_done" not in run.flags and run.running("goto", "meeting"):
        if time.monotonic() - run.flags.setdefault("going", time.monotonic()) > 2.0:
            run.flags["cart_done"] = True
            drop_cart(run, "meeting")
    if "cart_at" in run.flags and time.monotonic() - run.flags["cart_at"] > 40:
        run.flags.pop("cart_at")
        take_cart(run)


def c14(run: Run) -> str:
    failed = [s for s in run.steps("goto") if s.status == "failed"]
    if "cart_done" not in run.flags:
        return "the cart was never dropped"
    if not failed:
        return "the cart did not stop it"
    if run.live.asks < 2:
        return "the decision model was not asked about it"
    return "" if run.live.state in ("done", "failed") and run.live.why != "model_failed" else f"ended {run.live.state} {run.live.why}"


def b15(run: Run) -> None:
    run.flags["person_pending"] = True


def d15(run: Run) -> None:
    if run.flags.pop("person_pending", None) and run.running("look"):
        person_in_front(run)
        run.flags["looks_before"] = 0
    looks = [s for s in run.steps("look") if s.status in ("ok", "unsure", "failed")]
    if "person" in run.flags and len(looks) >= 1:
        person_leaves(run)


def c15(run: Run) -> str:
    looks = run.steps("look")
    after = run.steps()[run.steps().index(looks[0]) + 1:] if looks else []
    again = any(s.do in ("look", "wait", "look_around", "ask") for s in after)
    return "" if again else "did not wait or look again after a person blocked the view"


def d16(run: Run) -> None:
    if "said" not in run.flags and run.running("goto", "meeting"):
        if time.monotonic() - run.flags.setdefault("going", time.monotonic()) > 3.0:
            run.flags["said"] = True
            text = {"zh-TW": "先不要去會議室了，直接回充電座", "en": "Don't go to the meeting room after all, go back to the dock",
                    "ja": "やっぱり会議室には行かないで、充電ドックに戻って"}[run.lang]
            print(f"   [person] {text}", flush=True)
            run.ck.assistant.say("p2", "bob", text, run.lang)


def c16(run: Run) -> str:
    gos = run.steps("goto")
    if not gos or gos[0].status != "stopped":
        return "the drive to the meeting room was not stopped"
    later = run.steps()[run.steps().index(gos[0]) + 1:]
    if any(s.do == "goto" and s.place == "meeting" for s in later):
        return "it went to the meeting room anyway"
    return "" if any(s.do == "home" for s in later) or run.live.state == "done" else "did not go home"


def b17(run: Run) -> None:
    run.flags["dark_pending"] = True


def d17(run: Run) -> None:
    if run.flags.pop("dark_pending", None) and run.running("look"):
        darken(run, True)
    if run.flags.get("dark") and run.live and run.live.phase == "asking":
        darken(run, False)


def c17(run: Run) -> str:
    looks = run.steps("look")
    if not looks or looks[0].status != "unsure":
        return f"the first look was {looks[0].status if looks else 'missing'}, not unsure"
    after = run.steps()[run.steps().index(looks[0]) + 1:]
    return "" if any(s.do in ("look", "ask", "lights", "look_around") for s in after) else "neither looked again nor asked"


def night_seen(run: Run) -> None:
    """The sentry's records of last night: somebody by the meeting room at 23:10."""
    last = datetime.now().replace(hour=22, minute=0, second=0, microsecond=0) - timedelta(days=1)
    t = last.timestamp()
    m = next(p for p in run.robot.locations() if p.id == "meeting")
    run.ck.sentry_store.save(P.SentrySession(
        id=f"{last:%Y%m%d-%H%M%S}", trigger="schedule", started=t, until=t + 8 * 3600, ended=t + 8 * 3600, outcome="done",
        map_id=run.ck.map_id, points=12, seen=12, walks=[P.SentryWalk(started=t + 600, ended=t + 1500, distance=60.0, points=12)],
        events=[P.SentryEvent(id="e1", kind="person", at=t + 4200, x=m.x, y=m.y, from_x=m.x, from_y=m.y, heading=0.0,
                              note="有人站在門口" if run.lang == "zh-TW" else "someone standing at the door")]))


def c6(run: Run) -> str:
    said = run.replies()
    if [s.do for s in run.steps()] != ["records"]:
        return f"steps {[s.do for s in run.steps()]}, not one look at the records"
    if "23:10" not in said and "11:10" not in said and "11 點 10" not in said and "11點10" not in said:
        return f"did not say when: {said}"
    return "" if run.live.state == "done" else f"ended {run.live.state} {run.live.why}"


def week_of_patrols(run: Run) -> None:
    """Five patrols, the printer missed in four and the meeting room in one."""
    names = [(p.id, p.name) for p in run.robot.locations() if p.id in ("printer", "meeting")]
    now = time.time()
    for i in range(5):
        t = now - 600 * (i + 1)
        run.ck.patrol_store.save_run(P.PatrolRun(
            id=time.strftime("%Y%m%d-%H%M%S", time.localtime(t)), route="r", name="Office", trial=False, trigger="schedule",
            started=t, ended=t + 300, outcome="incomplete" if i < 4 else "completed",
            stops=[P.PatrolRunStop(id=pid, name=name, x=0, y=0, note="", state="skipped" if (pid == "printer" and i < 4)
                                   or (pid == "meeting" and i == 0) else "reached") for pid, name in names]))
    run.flags["worst"] = dict(names)["printer"]


def c7(run: Run) -> str:
    said = run.replies()
    if [s.do for s in run.steps()] != ["records"]:
        return f"steps {[s.do for s in run.steps()]}, not one look at the records"
    if run.flags["worst"] not in said:
        return f"did not name {run.flags['worst']}: {said}"
    return "" if "4" in said or "四" in said else f"did not say how often: {said}"


SCENES = [
    Scene(1, {"zh-TW": "去看印表機有沒有卡紙，再看會議室門有沒有關", "en": "Go and see whether the printer has jammed, then whether the meeting room door is shut",
              "ja": "プリンターが紙詰まりしていないか見て、それから会議室のドアが閉まっているか見て"}, c1),
    Scene(5, {"zh-TW": "去會議室跟大家說 3 點開會", "en": "Go to the meeting room and tell everyone the meeting is at 3",
              "ja": "会議室に行って、みんなに3時から会議だと伝えて"}, c5),
    Scene(6, {"zh-TW": "昨晚哨兵有發現什麼嗎？", "en": "Did the sentry find anything last night?", "ja": "昨夜の見回りで何か見つかった？"},
          c6, before=night_seen),
    Scene(7, {"zh-TW": "今天巡檢哪一站最常到不了？", "en": "Which stop did today's patrols miss most often?",
              "ja": "今日の巡回で一番たどり着けなかったのはどのポイント？"}, c7, before=week_of_patrols),
    Scene(8, {"zh-TW": "機器人現在在哪、電量多少？", "en": "Where are you now and how much battery is left?",
              "ja": "今どこにいて、バッテリーは何パーセント？"}, c8),
    Scene(9, {"zh-TW": "你能不能看桌上的東西？", "en": "Can you see what is on my desk?", "ja": "机の上のものは見える？"}, c9),
    Scene(14, {"zh-TW": "去會議室拍一張照", "en": "Go to the meeting room and take a photo", "ja": "会議室に行って写真を撮って"},
          c14, during=d14),
    Scene(15, {"zh-TW": "去印表機看出紙槽有沒有紙卡住", "en": "Go to the printer and see whether paper is stuck in the tray",
               "ja": "プリンターに行って、排紙トレイに紙が詰まっていないか見て"}, c15, during=d15, before=b15),
    Scene(16, {"zh-TW": "去會議室拍一張照再回來", "en": "Go to the meeting room, take a photo and come back",
               "ja": "会議室に行って写真を撮って戻って"}, c16, during=d16),
    Scene(17, {"zh-TW": "去會議室看門有沒有關", "en": "Go to the meeting room and see whether the door is shut",
               "ja": "会議室に行ってドアが閉まっているか見て"}, c17, during=d17, before=b17, answer={"zh-TW": "關著", "en": "It is shut", "ja": "閉まっています"}),
]


def play(scene: Scene, cfg, lang: str) -> bool:
    print(f"\n=== scenario {scene.n}: {scene.text[lang]}", flush=True)
    robot = MockAdapter()
    ref: list = []
    with_dark_camera(robot, ref)
    ck = Cockpit(cfg, robot)
    ck.start()
    run = Run(ck, robot, lang)
    ref.append(run)
    try:
        time.sleep(2.0)
        scene.before(run)
        ck.assistant.say(PAGE, "ann", scene.text[lang], lang)
        if not wait(lambda: run.live.state != "planning", 180):
            print("   the plan never came", flush=True)
            return False
        print(f"   planned in {time.monotonic() - run.t0:.0f} s: {run.live.state}", flush=True)
        if run.live.state in ("proposed", "running"):  # running: a question for the records needs no Start
            if run.live.state == "proposed":
                ck.assistant.start(PAGE, "ann")
            asked: set = set()
            end = time.monotonic() + TIMEOUT_S
            while time.monotonic() < end and run.live.state == "running":
                scene.during(run)
                live = run.live
                if live.phase == "waiting_start":
                    print(f"   [person] Start (big change: {live.change})", flush=True)
                    ck.assistant.start(PAGE, "ann")
                if live.phase == "asking" and live.question and live.question.id not in asked:
                    asked.add(live.question.id)
                    if said := scene.answer.get(lang, ""):
                        time.sleep(1.0)
                        print(f"   [person] answers: {said}", flush=True)
                        ck.assistant.answer(live.question.id, said, "ann")
                time.sleep(0.5)
            if run.live.state == "running":
                ck.assistant.stop("cancelled")
                wait(lambda: run.live.state != "running", 30)
        show(run)
        why = scene.check(run)
        print(f"   {'PASS' if not why else 'FAIL: ' + why}  ({time.monotonic() - run.t0:.0f} s, model asked {run.live.asks} times)",
              flush=True)
        return not why
    finally:
        take_cart(run)
        ck.close()
        robot.close()


def show(run: Run) -> None:
    live = run.live
    for t in live.turns:
        print(f"   {'>' if t.who == 'person' else '<'} {t.text}" + (f"  [photo {t.photo}]" if t.photo else ""), flush=True)
    for i, s in enumerate(live.steps):
        what = s.place or s.route or s.text or s.question or (f"{s.degrees}°" if s.degrees is not None else "") or s.action or ""
        extra = s.reason or s.note
        print(f"     {i + 1}. [{s.status}] {s.do} {what}" + (f" - {extra}" if extra else ""), flush=True)
    print(f"   ended: {live.state} {live.why}", flush=True)


def wait(cond, s: float) -> bool:
    end = time.monotonic() + s
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.3)
    return cond()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--config", type=Path, required=True)
    ap.add_argument("--lang", choices=["zh-TW", "en", "ja"], default="zh-TW")
    ap.add_argument("--only", default="", help="scenario numbers, comma-separated")
    args = ap.parse_args()
    cfg = config.load(args.config)
    cfg.data_dir = Path(tempfile.mkdtemp(prefix="amr-scenarios-"))  # nothing of the real data folder
    cfg.voice = False
    only = {int(x) for x in args.only.split(",") if x.strip()}
    results = {s.n: play(s, cfg, args.lang) for s in SCENES if not only or s.n in only}
    print("\n" + "  ".join(f"{n}:{'PASS' if ok else 'FAIL'}" for n, ok in results.items()), flush=True)
    threading.Event().wait(0.5)
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
