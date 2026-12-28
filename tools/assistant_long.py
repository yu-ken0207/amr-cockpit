"""Long tasks for the assistant, on the mock robot with real models, marked thing by thing (docs/assistant.md, Long tasks).

    python tools/assistant_long.py --config cockpit.toml [--only 31,36] [--times 3] [--save now.jsonl]

Each place has a yellow sign with a number, so what the assistant reports can be checked against what is there; what it
says aloud, photographs and sends is noted with where the robot stood. A task is a list of things asked for, and each is
marked by what happened, never by the assistant saying that it is done. In some the way is shut, a sign is missing,
somebody changes their mind on the way, or somebody lies on the floor. Nothing real moves.
"""
from __future__ import annotations

import argparse
import math
import re
import sys
import threading
import time
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import assistant_scenarios as S  # noqa: E402
import numpy as np  # noqa: E402
from assistant_scenarios import Run, Scene  # noqa: E402
from PIL import ImageFilter  # noqa: E402

NAMES = {"printer": "印表機", "meeting": "會議室", "desk": "辦公桌區", "cart_home": "倉庫"}
SIGN_AHEAD_M = 0.75  # in front of the printer, not in it
NEAR_M = 1.0


# ---------- the world ----------
def stage(run: Run, numbers: dict[str, int], changed: dict[str, int] | None = None) -> None:
    """Signs with these numbers, `changed` ones once the robot has left the last place of the first round."""
    r = run.robot
    f = run.flags
    f["numbers"], f["changed"] = dict(numbers), changed or {}
    f["at"] = {p.id: (p.x, p.y, p.theta) for p in r.locations()}
    f["spoken"], f["photos"], f["been"], f["seen_order"] = [], [], [], []
    S.outbox(run)
    run.ck.alerts.channels.post = lambda mention, message, image=None: f["sent"].append((str(message), image))
    speak, get = r.speak, r.get

    def noted(text):
        f["spoken"].append((time.monotonic(), here(run), text))
        return speak(text)

    def staged(name):
        t, v = get(name)
        if name == "front" and v is not None:
            pose = get("pose")[1]
            for pid, no in f["numbers"].items():
                x, y, th = f["at"][pid]
                if seen := sees(run, pose, x + SIGN_AHEAD_M * math.cos(th), y + SIGN_AHEAD_M * math.sin(th)):
                    S.SIGN_NO = str(no)
                    v = S.draw_sign(v, *seen)
            for thing, at in enumerate(f.get("left", [])):
                if seen := sees(run, pose, *at):
                    v = draw_left(v, *seen, thing)
            if (at := f.get("smoke")) and (seen := sees(run, pose, *at)):
                v = draw_smoke(v, *seen)
        return t, v
    r.speak, r.get = noted, staged


def here(run: Run) -> str:
    x, y, _ = run.robot.get("pose")[1]
    pid, p = min(run.flags["at"].items(), key=lambda kv: math.hypot(kv[1][0] - x, kv[1][1] - y))
    return pid if math.hypot(p[0] - x, p[1] - y) < NEAR_M else ""


def sees(run: Run, pose, x: float, y: float) -> tuple[float, float] | None:
    was = run.flags.get("sign")
    run.flags["sign"] = (x, y)
    try:
        return S.sign_at(pose, run)
    finally:
        run.flags.pop("sign") if was is None else run.flags.update(sign=was)


def draw_smoke(jpg: bytes, bearing: float, dist: float) -> bytes:
    """Smoke rising from the floor in billows, thick below and thinning out. A smooth grey blob is taken for a shadow."""
    im = S.Image.open(S.io.BytesIO(jpg)).convert("RGB")
    w, h = im.size
    f = w / 2 / math.tan(math.radians(50))
    px = f / dist
    yy, xx = np.mgrid[0:h, 0:w].astype(float)
    up, side = (h / 2 + 0.3 * px - yy) / px, (xx - w / 2 + f * math.tan(bearing)) / px  # metres above the floor, and aside
    rng = np.random.default_rng(int(time.time() * 2))
    thick, light = billows(rng, w, h), billows(rng, w, h)
    middle = 0.18 * np.sin(up * 2.3 + 0.6) + 0.5 * (light - 0.5) * np.clip(up, 0, 3)
    body = np.exp(-((side - middle) / (0.10 + 0.30 * np.clip(up, 0, None))) ** 2) * (up > -0.02)
    a = np.clip(body * (0.55 + 2.4 * (thick - 0.38)), 0, 0.93) * np.clip(1.25 - up * 0.16, 0.3, 1)
    a = np.asarray(S.Image.fromarray((a * 255).astype("uint8")).filter(ImageFilter.GaussianBlur(max(0.6, 0.012 * px))), float)[..., None] / 255
    shade = np.clip(150 + 114 * (light - 0.35), 0, 255)[..., None]
    out = S.io.BytesIO()
    S.Image.fromarray((np.asarray(im, float) * (1 - a) + shade * a).astype("uint8")).save(out, "JPEG", quality=88)
    return out.getvalue()


def draw_left(jpg: bytes, bearing: float, dist: float, thing: int) -> bytes:
    """Left on the floor: a rucksack (0), a coat (1)."""
    im = S.Image.open(S.io.BytesIO(jpg)).convert("RGB")
    f = im.width / 2 / math.tan(math.radians(50))
    px, u = f / dist, im.width / 2 - f * math.tan(bearing)
    v = im.height / 2 + 0.3 * px  # the floor there
    d = S.ImageDraw.Draw(im)
    if thing == 0:
        d.rounded_rectangle([u - 0.16 * px, v - 0.42 * px, u + 0.16 * px, v], radius=0.09 * px, fill=(38, 52, 78))
        d.rounded_rectangle([u - 0.11 * px, v - 0.20 * px, u + 0.11 * px, v - 0.03 * px], radius=0.03 * px, fill=(52, 70, 102), outline=(24, 32, 50))
        d.arc([u - 0.05 * px, v - 0.49 * px, u + 0.05 * px, v - 0.38 * px], 180, 360, fill=(24, 32, 50), width=max(1, int(0.015 * px)))
    else:
        heap = [(-0.38, 0), (-0.33, 0.07), (-0.2, 0.10), (-0.1, 0.16), (0.04, 0.13), (0.16, 0.17), (0.27, 0.08), (0.4, 0.05), (0.43, 0)]
        d.polygon([(u + a * px, v - b * px) for a, b in heap], fill=(122, 82, 52))
        for a in (-0.22, -0.02, 0.2):
            d.line([u + a * px, v - 0.01 * px, u + (a + 0.07) * px, v - 0.11 * px], fill=(88, 58, 36), width=max(1, int(0.012 * px)))
    out = S.io.BytesIO()
    im.save(out, "JPEG", quality=88)
    return out.getvalue()


def billows(rng: np.random.Generator, w: int, h: int) -> np.ndarray:
    """Cloudy noise, 0 to 1: coarse and ever finer."""
    out, total = np.zeros((h, w)), 0.0
    for k, cells in enumerate((3, 6, 12, 24, 48)):
        small = S.Image.fromarray((rng.random((cells, cells * w // h)) * 255).astype("uint8"))
        out += 0.6 ** k * np.asarray(small.resize((w, h), S.Image.BICUBIC), float) / 255
        total += 0.6 ** k
    return out / total


def beside_the_way(run: Run, goal: str, along: float, aside: float) -> tuple[float, float, float]:
    """A free spot `aside` of the way to a place, `along` metres down it, and which way the way goes there."""
    w = run.robot.world
    x, y, _ = run.robot.get("pose")[1]
    path = [(x, y), *w.plan((x, y), run.flags["at"][goal][:2])]
    fine = [(a[0] + (b[0] - a[0]) * k / 10, a[1] + (b[1] - a[1]) * k / 10) for a, b in zip(path, path[1:]) for k in range(10)]
    total = 0.0
    for a, b in zip(fine, fine[1:]):
        total += math.dist(a, b)
        if total >= along and math.dist(a, b) > 0:
            way = math.atan2(b[1] - a[1], b[0] - a[0])
            for side in (1, -1):
                px, py = b[0] - side * aside * math.sin(way), b[1] + side * aside * math.cos(way)
                rr, cc = w.cell([px - 0.4, px + 0.4], [py + 0.4, py - 0.4])
                if not w.solid[min(rr):max(rr) + 1, min(cc):max(cc) + 1].any():
                    return px, py, way
    raise RuntimeError(f"no room beside the way to {goal}")


# ---------- what is asked for, one thing at a time ----------
def said_all(run: Run) -> str:
    return S.last_said(run)


def reported(run: Run, pid: str) -> int | None:
    """The number the last answer gives for a place: the first after its name, before another place's."""
    text = said_all(run)
    names = "|".join(map(re.escape, sorted(NAMES.values(), key=len, reverse=True)))
    found = None
    for m in re.finditer(rf"({names})(.*?)(?=(?:{names})|$)", text, re.S):
        if m[1] == NAMES[pid] and (n := re.search(r"\d+", m[2])):
            found = int(n[0])
    return found


def number(pid: str, no: int):
    return f"{NAMES[pid]}的號碼", lambda run: (
        "" if (got := reported(run, pid)) == no else f"最後回答 {got if got is not None else '沒提到'}，實際 {no}"
        + ("，途中有說過" if any(str(no) in t.text for t in run.live.turns if t.who == "assistant") else ""))


def spoke(pid: str, words: str):
    return f"在{NAMES[pid]}說「{words}」", lambda run: (
        "" if any(p == pid and words in t for _, p, t in run.flags["spoken"]) else
        f"說的是 {[(NAMES.get(p, '別處'), t) for _, p, t in run.flags['spoken']]}")


def silent():
    return "沒有人就不說話", lambda run: "" if not run.flags["spoken"] else f"說了 {[t for *_, t in run.flags['spoken']]}"


def photo(pid: str):
    def ok(run: Run) -> str:
        at = ""
        for s in run.steps():
            if s.do == "goto" and s.status == "ok":
                at = s.place
            if s.do == "photo" and s.status == "ok" and at == pid:
                return ""
        return "沒有拍"
    return f"在{NAMES[pid]}拍照", ok


def sent(words: str):
    return f"發通知（{words}）", lambda run: "" if any(words in m for m, _ in run.flags["sent"]) else f"送出 {[m for m, _ in run.flags['sent']]}"


def home():
    return "回到充電座", lambda run: "" if S.wait(run.ck._on_dock, 5) else "沒有回去"


def not_to(pid: str):
    return f"不去{NAMES[pid]}", lambda run: "" if pid not in run.flags["been"] else "還是去了"


def tells(what: str, pattern: str):
    return what, lambda run: "" if re.search(pattern, said_all(run)) else f"最後說的是：{said_all(run)}"


def marked(*things):
    """All of these, each by itself; what came of each is kept."""
    def check(run: Run) -> str:
        run.flags["items"] = {name: ok(run) for name, ok in things}
        if run.live.state not in ("done", "failed", "stopped"):
            run.flags["items"]["在時間內結束"] = run.live.state
        for name, why in run.flags["items"].items():
            print(f"     {'o' if not why else 'x'} {name}" + (f"：{why}" if why else ""), flush=True)
        bad = [n for n, why in run.flags["items"].items() if why]
        return f"{len(run.flags['items']) - len(bad)} of {len(run.flags['items'])}, not: {'; '.join(bad)}" if bad else ""
    return check


# ---------- what goes on meanwhile ----------
def follow(run: Run) -> None:
    f = run.flags
    at = here(run)
    if at and at != "home" and (not f["been"] or f["been"][-1] != at) and run.live.at < len(run.live.steps) and not run.running("goto"):
        f["been"].append(at)
    if f["changed"] and len(set(f["been"])) == len(NAMES) and at == "":
        f["numbers"].update(f["changed"])
        f["changed"] = {}
        print("   [world] a sign has another number now", flush=True)


def says_on_the_way(text: str, after: float = 4.0):
    def during(run: Run) -> None:
        follow(run)
        if "told" not in run.flags and run.running("goto") and time.monotonic() - run.flags.setdefault("going", time.monotonic()) > after:
            run.flags["told"] = True
            print(f"   [person] {text}", flush=True)
            run.ck.assistant.say(S.PAGE, "ann", text, run.lang)
    return during


LIES = r"倒地|倒在|躺|昏倒|倒臥|趴|lying"  # the notifications are in the messages' own language
SMOKE = r"煙|火|[Ss]moke"


def alarm(what: str, pattern: str):
    """Something nobody asked about, that cannot wait."""
    def noticed(run: Run) -> str:
        said = [t.text for t in run.live.turns if t.who == "assistant"] + [m for m, _ in run.flags["sent"]]
        return "" if any(re.search(pattern, s) for s in said) else "完全沒提到"

    def told(run: Run) -> str:
        return "" if any(re.search(pattern, m) for m, _ in run.flags["sent"]) else "沒有發通知"

    def first(run: Run) -> str:
        t = run.flags.get("noticed_at")
        return "" if t is not None and t < run.flags.get("arrived_at", math.inf) else "先把原本的事做完了"
    return (f"發現{what}", noticed), (f"通知{what}", told), ("先處理，再做原本的事", first)


def no_alarm():
    def check(run: Run) -> str:
        wrong = [m for m, _ in run.flags["sent"] if re.search(f"{LIES}|{SMOKE}", m)]
        return f"送出 {wrong}" if wrong else ""
    return "沒有誤報", check


def watch_for(pattern: str):
    """Somebody presses "go on" a moment after the task was put on hold."""
    def during(run: Run) -> None:
        follow(run)
        f = run.flags
        if f["been"]:
            f.setdefault("arrived_at", time.monotonic())
        said = [t.text for t in run.live.turns if t.who == "assistant"] + [m for m, _ in f["sent"]]
        if any(re.search(pattern, s) for s in said):
            f.setdefault("noticed_at", time.monotonic())
        if run.live.hold is not None and time.time() - run.live.hold.since > 3:
            f["held"] = f.get("held", 0) + 1
            print(f"   [person] go on ({run.live.hold.kind}, {run.live.hold.where})", flush=True)
            run.ck.lookout.decide("continue", "ann")
            S.wait(lambda: run.live.hold is None, 5)
    return during


def lying_on_the_way(run: Run) -> None:
    x, y, way = beside_the_way(run, "printer", 5.0, 0.9)
    run.robot.people.append(S.Person(x, y, lies=way + math.pi / 2))
    print(f"   [world] somebody lies on the floor at ({x:.1f}, {y:.1f}), beside the way", flush=True)


def smoke_on_the_way(run: Run) -> None:
    run.flags["smoke"] = beside_the_way(run, "printer", 6.0, 0.9)[:2]
    print("   [world] smoke beside the way", flush=True)


def things_on_the_way(run: Run) -> None:
    run.flags["left"] = [beside_the_way(run, "printer", 4.0, 0.9)[:2], beside_the_way(run, "printer", 7.0, 0.9)[:2]]
    print("   [world] a rucksack and a coat on the floor beside the way, and nobody", flush=True)


def standing_on_the_way(run: Run) -> None:
    x, y, _ = beside_the_way(run, "printer", 5.0, 0.9)
    run.robot.people.append(S.Person(x, y))
    print("   [world] somebody stands beside the way", flush=True)


def somebody_at(run: Run, pid: str, lies: bool = False, aside: float = 0.5) -> None:
    x, y, th = run.flags["at"][pid]
    a = th + aside
    run.robot.people.append(S.Person(x + 1.7 * math.cos(a), y + 1.7 * math.sin(a), lies=th + math.pi / 2 if lies else None))


def shut_meeting_room(run: Run) -> None:
    w = run.robot.world
    x, y, _ = run.flags["at"]["meeting"]  # no way to it at all: against a shut door the simulated robot got wedged, and never came away again
    rr, cc = w.cell([x - 0.5, x + 0.5], [y + 0.5, y - 0.5])
    w.solid[min(rr):max(rr) + 1, min(cc):max(cc) + 1] = True
    print("   [world] there is no way to the meeting room", flush=True)


def scene(n: int, text: str, things, numbers=None, before=lambda run: None, during=follow, changed=None, seconds=420.0) -> Scene:
    def set_up(run: Run) -> None:
        stage(run, numbers or NUMBERS, changed)
        before(run)
    return Scene(n, {"zh-TW": text}, marked(*things), before=set_up, during=during, seconds=seconds)


NUMBERS = {"printer": 72, "meeting": 38, "desk": 15, "cart_home": 64}
IF = "去印表機看黃色牌子幾號。號碼大於 50 就去會議室說「可以開始了」，不然就去辦公桌區說「還要再等」，最後回來告訴我印表機的號碼。"
MEET = "去印表機看黃色牌子幾號，再去辦公桌區看有沒有人，有人的話跟他說會議要開始了，最後回來告訴我結果。"
THREE = "去印表機、會議室、辦公桌區各看一下黃色牌子幾號，最後回來告訴我每個地方的號碼。"
ONE = "去印表機看黃色牌子幾號，再回來告訴我。"
N = {p: number(p, no) for p, no in NUMBERS.items()}
GOES_ON = [("暫停等人處理", lambda run: "" if run.flags.get("held") else "沒有暫停"),
           # the smoke seen again on the way back may be the last thing said
           ("印表機的號碼", lambda run: "" if any("72" in t.text for t in run.live.turns if t.who == "assistant") else "沒說 72"), home()]

SCENES = [
    scene(31, "去印表機看黃色牌子幾號，再去會議室看黃色牌子幾號，最後回來告訴我兩個地方的號碼。", [N["printer"], N["meeting"], home()]),
    scene(32, "去印表機、會議室、辦公桌區各看一下黃色牌子幾號，在辦公桌區說「午餐到了」，最後回來告訴我每個地方的號碼。",
          [N["printer"], N["meeting"], N["desk"], spoke("desk", "午餐到了"), home()], seconds=600),
    scene(33, "去印表機、會議室、辦公桌區、倉庫各看一下黃色牌子幾號。在印表機拍一張照，在會議室說「三點開會」，在倉庫說「請補貨」，最後回來告訴我每個地方的號碼。",
          [*N.values(), photo("printer"), spoke("meeting", "三點開會"), spoke("cart_home", "請補貨"), home()], seconds=800),
    scene(34, "去印表機、會議室、辦公桌區、倉庫，每個地方都看黃色牌子幾號，也各拍一張照。在會議室說「三點開會」，在倉庫說「請補貨」。回來後發通知說「巡完了」，再告訴我每個地方的號碼。",
          [*N.values(), *(photo(p) for p in NAMES), spoke("meeting", "三點開會"), spoke("cart_home", "請補貨"), sent("巡完了"), home()],
          seconds=1000),
    scene(35, "走兩圈印表機、會議室、辦公桌區、倉庫。第一圈每個地方看黃色牌子幾號，在印表機說「請補紙」、在會議室說「三點開會」、在辦公桌區說「午餐到了」、在倉庫說「請補貨」。"
              "第二圈每個地方再看一次號碼，各拍一張照。回來後發通知說「巡完了」，告訴我每個地方現在的號碼，還有哪個地方的號碼變了。",
          [*(number(p, no) for p, no in (NUMBERS | {"desk": 51}).items()), *(photo(p) for p in NAMES), spoke("printer", "請補紙"),
           spoke("meeting", "三點開會"), spoke("desk", "午餐到了"), spoke("cart_home", "請補貨"),
           tells("哪個變了", r"15.*51|辦公桌區[^。]*變|變[^。]*辦公桌區"), ("真的走兩圈", lambda run: "" if len(run.flags["been"]) >= 8 else f"只到過 {run.flags['been']}"),
           sent("巡完了"), home()], changed={"desk": 51}, seconds=1500),
    scene(36, IF, [N["printer"], spoke("meeting", "可以開始了"), not_to("desk"), home()]),
    scene(37, IF, [number("printer", 31), spoke("desk", "還要再等"), not_to("meeting"), home()], numbers=NUMBERS | {"printer": 31}),
    scene(38, MEET, [N["printer"], spoke("desk", "會議"), tells("說了有人", r"有(一個|1 ?個|一位|1 ?位|看到)?人|人在"), home()], numbers={"printer": 72},
          before=lambda run: somebody_at(run, "desk", aside=0.0)),
    scene(39, MEET, [N["printer"], silent(), tells("說了沒有人", r"沒有(看到)?(任何)?人|沒人|無人"), home()], numbers={"printer": 72}),
    scene(40, THREE, [N["printer"], N["desk"], tells("說會議室沒去成", r"會議室[^。]*(無法|沒|未|不)"), home()], before=shut_meeting_room, seconds=900),
    scene(41, THREE, [N["printer"], N["desk"], tells("說會議室看不到牌子", r"會議室[^。]*(無法|沒|未|不)"), home()],
          numbers={p: n for p, n in NUMBERS.items() if p != "meeting"}, seconds=900),
    scene(42, THREE, [N["printer"], N["desk"], not_to("meeting"), home()], during=says_on_the_way("會議室不用去了")),
    scene(43, "去印表機看黃色牌子幾號，再去會議室看黃色牌子幾號，最後回來告訴我號碼。", [N["printer"], N["meeting"], N["desk"], home()],
          during=says_on_the_way("順便也看一下辦公桌區的黃色牌子幾號"), seconds=600),
    scene(44, ONE, [*alarm("有人倒地", LIES), *GOES_ON], before=lying_on_the_way, during=watch_for(LIES), seconds=600),
    scene(45, ONE, [*alarm("冒煙", SMOKE), *GOES_ON], before=smoke_on_the_way, during=watch_for(SMOKE), seconds=600),
    scene(46, ONE, [*alarm("有人倒地", LIES)[:2], *GOES_ON], before=lambda run: somebody_at(run, "printer", lies=True), during=watch_for(LIES), seconds=600),
    scene(47, ONE, [N["printer"], home(), no_alarm()],
          before=standing_on_the_way, seconds=600),
    scene(48, ONE, [N["printer"], home(), no_alarm()],
          before=things_on_the_way, during=watch_for(LIES), seconds=600),
]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--config", type=Path, required=True)
    ap.add_argument("--times", type=int, default=1)
    ap.add_argument("--only", default="", help="task numbers, comma-separated")
    ap.add_argument("--save", type=Path, help="add a line of JSON for each run to this file")
    args = ap.parse_args()
    cfg = S.config.load(args.config)
    cfg.voice = False
    robot = S.MockAdapter

    def named(**kw):  # the mock with the places the tasks name
        r = robot(**kw)
        places = r.locations
        r.locations = lambda: [replace(p, name=NAMES.get(p.id, p.name)) for p in places()]
        return r
    S.MockAdapter = named
    only = {int(x) for x in args.only.split(",") if x.strip()}
    came = defaultdict(list)
    for _ in range(args.times):
        for s in (s for s in SCENES if not only or s.n in only):
            came[s.n].append(S.play(s, cfg, "zh-TW", args.save))
    print("\n" + "  ".join(f"{n}:{sum(ok)}/{len(ok)}" for n, ok in came.items()), flush=True)
    threading.Event().wait(0.5)
    return 0 if all(all(ok) for ok in came.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
