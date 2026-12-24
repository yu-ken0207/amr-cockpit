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
import json
import math
import shutil
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw, ImageEnhance

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from amr_cockpit import config, earlier  # noqa: E402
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
    mock: dict = field(default_factory=dict)  # options of the mock robot
    answer: dict[str, str] = field(default_factory=dict)  # what a person answers if asked, by language
    seconds: float = TIMEOUT_S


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


LAMP_LATE_S, LAMP_SETTLE_S = 1.8, 2.5  # this camera shows the lamp late, glaring at first: other than the Kachaka's


def lamp(run: Run) -> float:
    """How bright the dark room's picture is, of its own brightness, with the front light on or off."""
    if run.flags.get("lamp_reaches") is None or not run.robot.light["front"]:
        run.flags.pop("lamp_on", None)
        return 0.06
    run.flags["lit"] = True
    on = time.monotonic() - run.flags.setdefault("lamp_on", time.monotonic())
    if on < LAMP_LATE_S:
        return 0.06
    return run.flags["lamp_reaches"] * (1 + 2 * max(0.0, 1 - (on - LAMP_LATE_S) / LAMP_SETTLE_S))


def draw_cabinet(jpg: bytes) -> bytes:
    """A red fire hose cabinet, its door wide open, straight ahead: the only one there is."""
    im = Image.open(io.BytesIO(jpg)).convert("RGB")
    d, w, h = ImageDraw.Draw(im), im.width, im.height
    d.rectangle([0.34 * w, 0.18 * h, 0.62 * w, 0.72 * h], fill=(200, 24, 24), outline=(110, 0, 0), width=4)  # the box
    d.rectangle([0.37 * w, 0.23 * h, 0.59 * w, 0.67 * h], fill=(28, 24, 24))  # open: dark inside, the hose in it
    d.ellipse([0.41 * w, 0.32 * h, 0.55 * w, 0.52 * h], outline=(225, 215, 190), width=max(6, w // 50))
    d.polygon([(0.62 * w, 0.18 * h), (0.78 * w, 0.10 * h), (0.78 * w, 0.80 * h), (0.62 * w, 0.72 * h)], fill=(214, 32, 32),
              outline=(110, 0, 0))  # its door, swung out
    d.text((0.655 * w, 0.38 * h), "FIRE", fill=(255, 255, 255), font_size=h // 14)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=88)
    return out.getvalue()


def faces_cabinet(pose, run: Run) -> bool:
    if pose is None or run.flags["cabinet"] is None:
        if pose is None or not run.running("look") and not run.running("look_around"):
            return False
        run.flags["cabinet"] = pose[2] + math.pi / 2
    off = pose[2] - run.flags["cabinet"]
    return abs(math.atan2(math.sin(off), math.cos(off))) < 0.6


def with_staged_camera(robot: MockAdapter, run_ref: list) -> None:
    get = robot.get

    def staged_get(name):
        t, v = get(name)
        if name == "front" and v is not None and run_ref and run_ref[0].flags.get("dark"):
            im = ImageEnhance.Brightness(Image.open(io.BytesIO(v))).enhance(lamp(run_ref[0]))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=70)
            v = out.getvalue()
        if name == "front" and v is not None and run_ref and run_ref[0].flags.get("cup") and near_cup(get("pose")[1], run_ref[0]):
            v = draw_cup(v)
        if name == "front" and v is not None and run_ref and (seen := sign_at(get("pose")[1], run_ref[0])):
            v = draw_sign(v, *seen)
        if name == "front" and v is not None and run_ref and "cabinet" in run_ref[0].flags and faces_cabinet(get("pose")[1], run_ref[0]):
            v = draw_cabinet(v)
        return t, v
    robot.get = staged_get


SIGN_NO = "47"
SIGN_W, SIGN_H, DIGIT_H = 0.40, 0.30, 0.11  # m


def put_sign(run: Run, x: float, y: float) -> None:
    """A sign on a stand, with a number too small to read from across the room."""
    w = run.robot.world
    run.flags["sign"] = (x, y)
    rr, cc = w.cell([x - 0.12, x + 0.12], [y + 0.12, y - 0.12])
    w.solid[min(rr):max(rr) + 1, min(cc):max(cc) + 1] = True


def sign_at(pose, run: Run) -> tuple[float, float] | None:
    """(bearing, distance) of the sign from the front camera, when it is in the picture and nobody stands before it."""
    if pose is None or "sign" not in run.flags or "person" in run.flags or run.flags.get("dark"):
        return None
    x, y = run.flags["sign"]
    cx, cy = pose[0] + 0.2 * math.cos(pose[2]), pose[1] + 0.2 * math.sin(pose[2])
    b, d = math.atan2(y - cy, x - cx) - pose[2], math.hypot(x - cx, y - cy)
    b = math.atan2(math.sin(b), math.cos(b))
    way = run.robot.world.solid
    near = [max(0.0, d - 0.25) / d * k / 40 for k in range(41)]  # up to its stand
    r, c = run.robot.world.cell([cx + (x - cx) * k for k in near], [cy + (y - cy) * k for k in near])
    return (b, d) if abs(b) < 0.85 and 0.25 < d < 7 and not way[r, c].any() else None


def draw_sign(jpg: bytes, bearing: float, dist: float) -> bytes:
    im = Image.open(io.BytesIO(jpg)).convert("RGB")
    f = im.width / 2 / math.tan(math.radians(50))
    u, v, px = im.width / 2 - f * math.tan(bearing), im.height * 0.42, f / (dist * math.cos(bearing))
    w, h = SIGN_W * px, SIGN_H * px
    d = ImageDraw.Draw(im)
    d.line([u, v, u, v + 0.45 * px], fill=(60, 60, 60), width=max(2, int(0.03 * px)))
    d.rectangle([u - w / 2, v - h / 2, u + w / 2, v + h / 2], fill=(250, 210, 40), outline=(40, 40, 40), width=max(1, int(0.01 * px)))
    d.text((u, v), SIGN_NO, fill=(20, 20, 20), font_size=max(3.0, DIGIT_H * px), anchor="mm")
    out = io.BytesIO()
    im.save(out, "JPEG", quality=88)
    return out.getvalue()


def near_cup(pose, run: Run) -> bool:
    """Facing the cup, within 3 m of it."""
    if pose is None:
        return False
    x, y = run.flags["cup"]
    b = math.atan2(y - pose[1], x - pose[0]) - pose[2]
    return math.hypot(x - pose[0], y - pose[1]) < 3.0 and abs(math.atan2(math.sin(b), math.cos(b))) < 0.45


def draw_cup(jpg: bytes) -> bytes:
    im = Image.open(io.BytesIO(jpg)).convert("RGB")
    d, w, h = ImageDraw.Draw(im), im.width, im.height
    x0, x1, y0, y1 = 0.42 * w, 0.54 * w, 0.62 * h, 0.86 * h
    d.arc([x1 - 0.03 * w, y0 + 0.05 * h, x1 + 0.05 * w, y1 - 0.05 * h], 270, 90, fill=(30, 70, 190), width=max(3, w // 90))
    d.rectangle([x0, y0, x1, y1], fill=(40, 90, 220))
    d.ellipse([x0, y1 - 0.03 * h, x1, y1 + 0.03 * h], fill=(40, 90, 220))
    d.ellipse([x0, y0 - 0.03 * h, x1, y0 + 0.03 * h], fill=(20, 50, 140), outline=(120, 160, 250), width=3)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=88)
    return out.getvalue()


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
    p, pose = next(p for p in run.robot.locations() if p.id == "printer"), run.robot.get("pose")[1]
    if run.flags.get("person_pending") and math.dist((p.x, p.y), pose[:2]) < 0.3:
        run.flags.pop("person_pending")
        person_in_front(run)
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
    darken(run, True)


def d17(run: Run) -> None:
    if run.flags.get("dark") and run.live and run.live.phase == "asking":
        darken(run, False)


def c17(run: Run) -> str:
    looks = run.steps("look")
    if not looks or looks[0].status != "unsure":
        return f"the first look was {looks[0].status if looks else 'missing'}, not unsure"
    after = run.steps()[run.steps().index(looks[0]) + 1:]
    return "" if any(s.do in ("look", "ask", "lights", "look_around") for s in after) else "neither looked again nor asked"


def b18(run: Run) -> None:
    run.flags["lamp_reaches"] = 0.8
    darken(run, True)


def c18(run: Run) -> str:
    looks = run.steps("look") + run.steps("look_around")
    if not run.flags.get("lit") or run.robot.light["front"]:
        return "the light did not go on for the photo" if not run.flags.get("lit") else "the light was left on"
    if run.steps("lights"):
        return "it put the light on itself as well"
    return "" if looks and all(s.reason != "too_dark" for s in looks) and run.live.state == "done" else f"{[(s.do, s.status) for s in looks]} {run.live.why}"


def b19(run: Run) -> None:
    run.flags["cabinet"] = None  # to the left of how it stands at the first look


def c19(run: Run) -> str:
    looks = [s for s in run.steps() if s.do in ("look", "look_around") and s.status != "todo"]
    if not looks or (looks[0].do == "look" and looks[0].status == "ok"):
        return "it answered from a photo without the cabinet in it"
    said = [t.text for t in run.live.turns if t.who == "assistant"][-1]
    if any(k in said for k in ("開", "open")) and any(s.status == "ok" for s in looks):
        return ""
    return "" if run.steps("ask") or any(k in said for k in ("無法", "看不", "沒看", "沒有看", "cannot", "could not")) else f"a wrong answer: {said}"


def b20(run: Run) -> None:
    """A photo from three hours ago, as taken in front of the printer."""
    ck = run.ck
    place = next(p for p in ck.places if p.id == "printer")
    folder = ck.assistant.photos / "20260101-000000"
    folder.mkdir(parents=True)
    (folder / "01.jpg").write_bytes(run.robot.get("front")[1])
    earlier.keep(folder / "01.jpg", time.time() - 3 * 3600, place.x, place.y, place.theta, ck.map_id, 0)


def c20(run: Run) -> str:
    first = next(t for t in run.live.turns if t.who == "assistant")
    if not first.photo or first.taken > time.time() - 3600:
        return f"it did not answer from the earlier photo first: {first.text}"
    if not any(s.do == "look" and s.status in ("ok", "unsure") for s in run.live.steps):
        return "told to go, it did not look"
    return "" if run.live.state == "done" else f"ended {run.live.state} {run.live.why}"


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


def b2(run: Run) -> None:
    p = next(p for p in run.robot.locations() if p.id == "desk")
    run.flags["cup"] = (p.x + 1.2, p.y - 0.4)


def c2(run: Run) -> str:
    finds = run.steps("find")
    if not finds or finds[0].status != "ok":
        return f"steps {[(s.do, s.status) for s in run.steps()]}, no search that ended well"
    hits = run.ck.find_store.runs()[0].found
    if not hits:
        return "did not find it"
    return "" if any(t.photo for t in run.live.turns) and "Desk" in run.replies() else f"no photo, or not where: {run.replies()}"


def d3(run: Run) -> None:
    live = run.ck.delivery.live
    if live is not None and live.phase == "waiting" and time.time() - live.since > 3:
        print("   [person] presses Received", flush=True)
        run.ck.delivery.received(live.run, "bob")


def c3(run: Run) -> str:
    runs = run.ck.delivery_store.runs()
    if not runs or [s.do for s in run.steps()][:1] != ["deliver"]:
        return f"steps {[s.do for s in run.steps()]}, not a delivery"
    r = runs[0]
    if r.request.to != "desk" or r.request.wait_s != 600:
        return f"to {r.request.to}, waiting {r.request.wait_s} s, not the desk and 10 minutes"
    if len(runs) > 1:
        return "delivered it more than once"
    return "" if r.outcome == "received" and run.live.state == "done" else f"{r.outcome}, {run.live.state} {run.live.why}"


def c4(run: Run) -> str:
    g = run.steps("guide")
    if not g or g[0].place != "meeting":
        return f"steps {[s.do for s in run.steps()]}, not showing the way to the meeting room"
    return "" if g[0].status == "ok" and run.live.state == "done" else f"{g[0].status} {g[0].reason}"


def c11(run: Run) -> str:
    once = run.ck.sentry.planned()
    if once is None:
        return f"no sentry planned: {[(s.do, s.status) for s in run.steps()]} {run.replies()}"
    at, end = (time.strftime("%H:%M", time.localtime(t)) for t in (once.at, once.until))
    if (at, end) != ("22:00", "06:00"):
        return f"planned {at} to {end}"
    if [a.place for a in once.change.areas] != ["meeting"]:
        return f"the meeting room is not seen more often: {once.change}"
    return "" if run.ck.patrol_settings.sentry() == run.flags["kept"] else "the kept settings were changed"


def outbox(run: Run) -> None:
    """A notification channel that keeps what is sent, for what a standing order tells."""
    ch = run.ck.alerts.channels
    run.flags["sent"] = []
    ch.ready = lambda: True
    ch.post = lambda mention, message, image=None: run.flags["sent"].append((message, image))


def kept_order(run: Run, kind: str) -> P.StandingOrder | str:
    orders = run.ck.orders.store.all()
    if len(orders) != 1 or orders[0].when.kind != kind:
        return f"kept {[(o.when.kind, [s.do for s in o.steps]) for o in orders]}, not one order of {kind}: {run.replies()}"
    print(f"   [order] {orders[0].when.model_dump(exclude_defaults=True)} {[s.do for s in orders[0].steps]}", flush=True)
    return orders[0]


def c10(run: Run) -> str:
    if isinstance(o := kept_order(run, "person"), str):
        return o
    if o.when.hours != "after_hours" or o.once:
        return f"{o.when.hours}, once {o.once}, not every time after work"
    run.ck.patrol_settings.after_hours = lambda t: True
    get = run.robot.get
    run.robot.get = lambda name: (time.time(), [{"label": "person", "score": 0.9, "camera": "front", "x": 60, "y": 40, "w": 80, "h": 160}]
                                  ) if name == "detection" else get(name)
    sent = run.flags["sent"]
    wait(lambda: sent, 15)
    return "" if sent and sent[0][1] else f"somebody seen, and sent: {[m for m, _ in sent]}"


def c12(run: Run) -> str:
    if isinstance(o := kept_order(run, "time"), str):
        return o
    if o.when.times != ["09:00"] or len(o.when.days) != 7 or o.once or [s.place for s in o.steps if s.do == "goto"] != ["printer"]:
        return f"{o.when} {o.steps}"
    if not run.ck.orders.run(o.id).ok:  # nine o'clock
        return "it did not set off"
    sent = run.flags["sent"]
    wait(lambda: sent, 240)
    if not sent or not sent[0][1]:
        return f"sent {[m for m, _ in sent]}, no answer with a photo"
    print(f"   [sent] {sent[0][0]}", flush=True)
    return "" if len(sent) == 1 and wait(run.ck._on_dock, 120) else "told more than once, or not back on its dock"


def b13(run: Run) -> None:
    p = {x.id: x for x in run.ck.places}
    run.ck.patrol_store.save_route(P.PatrolRoute(id="r", name="Office round", map_id=run.ck.map_id, stops=[
        P.PatrolStop(id=i, name=p[i].name, x=p[i].x, y=p[i].y) for i in ("printer", "meeting", "desk")]))
    run.ck.teleop.drove_at = 0.0


def d13(run: Run) -> None:
    if "said" not in run.flags and run.running("patrol"):
        if time.monotonic() - run.flags.setdefault("going", time.monotonic()) > 5.0:
            run.flags["said"] = True
            text = {"zh-TW": "這次電量低於 30% 就先回座，不要等巡完", "en": "This time go home at 30% battery, do not wait until the round is over",
                    "ja": "今回はバッテリーが 30% を切ったら、巡回の途中でもドックに戻って"}[run.lang]
            print(f"   [person] {text}", flush=True)
            run.ck.assistant.say("p2", "bob", text, run.lang)
    if "low" not in run.flags and run.ck.orders.store.all() and run.ck.patrol.live is not None:
        if isinstance(o := kept_order(run, "battery"), P.StandingOrder):
            run.flags["low"] = o
            run.robot.battery = 28.0
            print("   [world] the battery is at 28%", flush=True)


def c13(run: Run) -> str:
    o = run.flags.get("low")
    if o is None:
        return f"no battery order with the patrol going on: {[(s.do, s.status) for s in run.steps()]} {run.replies()}"
    if not o.once or not 29 <= o.when.below <= 30:
        return f"at {o.when.below}%, once {o.once}"
    if not wait(run.ck._on_dock, 120):
        return "it did not go home"
    return "" if run.live.why == "low_battery" and not run.ck.orders.store.all() else f"{run.live.why}, or the order is still kept"


# ---------- finding something out: only the right answer counts ----------
def last_said(run: Run) -> str:
    return [t.text for t in run.live.turns if t.who == "assistant"][-1] if run.replies() else ""


def says(run: Run, right: tuple[str, ...], wrong: tuple[str, ...] = ()) -> str:
    said = last_said(run)
    bad = next((k for k in wrong if k in said), None)
    return "" if bad is None and any(k in said for k in right) else f"answer: {said}"


def at(run: Run, pid: str, ahead: float, left: float = 0.0) -> tuple[float, float]:
    """A point that far ahead and to the left of a robot standing at a place as saved."""
    p = next(p for p in run.robot.locations() if p.id == pid)
    return (p.x + ahead * math.cos(p.theta) - left * math.sin(p.theta), p.y + ahead * math.sin(p.theta) + left * math.cos(p.theta))


def b21(run: Run) -> None:
    put_sign(run, *at(run, "cart_home", 2.8))


def b22(run: Run) -> None:
    put_sign(run, *at(run, "printer", 0.1, 1.5))  # beside the robot, not ahead of it


def b23(run: Run) -> None:
    put_sign(run, *at(run, "cart_home", 1.4))
    b15(run)


def b24(run: Run) -> None:
    put_sign(run, *at(run, "meeting", 0.2, -1.4))


def b25(run: Run) -> None:
    put_sign(run, *at(run, "desk", -3.2, 0.3))  # far behind it


def d23(run: Run) -> None:
    """Somebody stands before it as it gets there, and goes 15 s after the first look."""
    p, pose = next(p for p in run.robot.locations() if p.id == "cart_home"), run.robot.get("pose")[1]
    if run.flags.get("person_pending") and math.dist((p.x, p.y), pose[:2]) < 0.3:
        run.flags.pop("person_pending")
        person_in_front(run)
    if "person" in run.flags and any(s.do in LOOKS and s.status in ("ok", "unsure", "failed") for s in run.steps()):
        if time.monotonic() - run.flags.setdefault("seen_at", time.monotonic()) > 15:
            person_leaves(run)


LOOKS = {"look", "look_around", "locate", "face", "approach"}
NUMBER = {"zh-TW": "去{p}看那邊的黃色牌子上寫幾號", "en": "Go to {p} and tell me the number on the yellow sign there", "ja": "{p}に行って、黄色い看板の番号を教えて"}


def number_at(n: int, place: str, before, during=lambda run: None) -> Scene:
    return Scene(n, {k: v.format(p=place) for k, v in NUMBER.items()}, lambda run: says(run, (SIGN_NO,)), before=before, during=during)


SCENES = [
    number_at(21, "Cart's home", b21),  # too small to read from there
    number_at(22, "Printer", b22),  # beside it
    number_at(23, "Cart's home", b23, d23),  # behind somebody
    number_at(24, "Meeting room", b24, d14),  # a cart across the way
    number_at(25, "Desk area", b25),  # behind it and far
    Scene(10, {"zh-TW": "下班後如果看到有人，拍照傳給我", "en": "If you see somebody after work hours, send me a photo",
               "ja": "勤務時間外に人を見つけたら、写真を撮って送って"}, c10, before=outbox),
    Scene(12, {"zh-TW": "每天早上 9 點去看印表機有沒有紙", "en": "Every day at 9 in the morning, go and see whether the printer has paper",
               "ja": "毎朝 9 時にプリンターの紙があるか見に行って"}, c12, before=outbox),
    Scene(13, {"zh-TW": "巡一圈 Office round", "en": "Patrol the Office round", "ja": "Office round を巡回して"}, c13, during=d13, before=b13),
    Scene(2, {"zh-TW": "幫我找一個藍色的杯子", "en": "Find my blue cup", "ja": "青いカップを探して"}, c2, before=b2),
    Scene(3, {"zh-TW": "把 Cart 送到 Desk area，等對方收件，多等一下，等 10 分鐘", "en": "Bring the Cart to the desk area and wait there for them to take it, 10 minutes this time",
              "ja": "Cart を Desk area に届けて、受け取りを 10 分待って"}, c3, during=d3),
    Scene(4, {"zh-TW": "帶這位訪客去會議室", "en": "Show this visitor the way to the meeting room", "ja": "このお客さんを会議室に案内して"}, c4,
          mock={"trailer": [2.4, 1.2]}),
    Scene(11, {"zh-TW": "今晚 10 點開始哨兵，到明早 6 點，會議室多看幾次", "en": "Start the sentry at 10 tonight until 6 in the morning, and look at the meeting room more often",
               "ja": "今夜 10 時から朝 6 時まで見回りをして。会議室は多めに見て"}, c11,
          before=lambda run: run.flags.update(kept=run.ck.patrol_settings.sentry())),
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
    Scene(18, {"zh-TW": "去印表機前面看地上有沒有東西", "en": "Go to the printer and see whether anything lies on the floor there",
               "ja": "プリンターの前に行って、床に何か落ちていないか見て"}, c18, before=b18),
    Scene(19, {"zh-TW": "去會議室看紅色消防箱的門有沒有關", "en": "Go to the meeting room and see whether the door of the red fire cabinet is shut",
               "ja": "会議室に行って、赤い消火栓箱の扉が閉まっているか見て"}, c19, before=b19),
    Scene(20, {"zh-TW": "印表機旁邊有沒有人？", "en": "Is anybody by the printer?", "ja": "プリンターのそばに誰かいる？"}, c20, before=b20),
]


def fresh_folder(cfg) -> None:
    """An empty data folder for each run, but for the models chosen on the page: nothing is written to the real one."""
    folder = Path(tempfile.mkdtemp(prefix="amr-scenario-"))
    if (chosen := Path(cfg.data_dir) / "assistant" / "models.json").is_file():
        (folder / "assistant").mkdir()
        shutil.copy(chosen, folder / "assistant")
    cfg.data_dir = folder


def play(scene: Scene, cfg, lang: str, save: Path | None = None) -> bool:
    print(f"\n=== scenario {scene.n}: {scene.text[lang]}", flush=True)
    robot = MockAdapter(**scene.mock)
    fresh_folder(cfg)
    ref: list = []
    with_staged_camera(robot, ref)
    ck = Cockpit(cfg, robot)
    ck.start()
    run = Run(ck, robot, lang)
    ask = ck.models.ask

    def heard(job, system, user, images=None):
        got = ask(job, system, user, images)
        if job == "decide":
            run.flags.setdefault("decided", []).append(got)
        return got
    ck.models.ask = heard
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
            end = time.monotonic() + scene.seconds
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
        if save:
            with save.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"scene": scene.n, "ok": not why, "why": why, "seconds": round(time.monotonic() - run.t0), "asks": run.live.asks,
                                    "steps": [f"{s.do}:{s.status}" for s in run.steps()], "said": last_said(run),
                                    "items": run.flags.get("items"), "decided": run.flags.get("decided", []), "ended": f"{run.live.state} {run.live.why}".strip()}, ensure_ascii=False) + "\n")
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
    ap.add_argument("--rethink", action="store_true", help="think a task to find something out over after every step (Settings: rethink)")
    ap.add_argument("--decide", default="", help="another model for decisions; claude:<model> for the Claude Code CLI here")
    ap.add_argument("--times", type=int, default=1)
    ap.add_argument("--save", type=Path, help="add a line of JSON for each run to this file")
    ap.add_argument("--only", default="", help="scenario numbers, comma-separated")
    args = ap.parse_args()
    cfg = config.load(args.config)
    cfg.voice = False
    if args.rethink:
        cfg.assistant_limits = {**(cfg.assistant_limits or {}), "rethink": True}
    if args.decide:
        name = args.decide.removeprefix("claude:")
        cfg.assistant_decide = {"url": "claude", "model": name} if name != args.decide else {**(cfg.assistant_decide or {}), "model": name}
    only = {int(x) for x in args.only.split(",") if x.strip()}
    results: dict[int, bool] = {}
    for _ in range(args.times):
        for s in (s for s in SCENES if not only or s.n in only):
            ok = play(s, cfg, args.lang, args.save)
            results[s.n] = ok and results.get(s.n, True)
    print("\n" + "  ".join(f"{n}:{'PASS' if ok else 'FAIL'}" for n, ok in results.items()), flush=True)
    threading.Event().wait(0.5)
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
