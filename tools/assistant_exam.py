"""Ask the assistant a list of sentences many times over and count how often its plan is right (docs/assistant.md, The exam).

    python tools/assistant_exam.py --config cockpit.toml [--times 10] [--only 3,14] [--save now.json] [--compare before.json]

The sentences are in tools/assistant_exam.toml (--questions for another file), each with the steps and the words a right
answer has. The config's models are asked; the robot is the mock, in this process, and only plans are made: nothing runs.
--save keeps the counts, --compare shows them next to those of an earlier run. Exits with 1 when a sentence was ever wrong.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import re
import shutil
import sys
import tempfile
import time
import tomllib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from amr_cockpit import config  # noqa: E402
from amr_cockpit import protocol as P  # noqa: E402
from amr_cockpit.adapters.mock import MockAdapter  # noqa: E402
from amr_cockpit.server import Cockpit  # noqa: E402

SPOT = (2.4, 2.2)  # about here on the mock's map, the nearest place to its dock
NEAR_M = 0.3
KEYS = {"ask", "said", "steps", "says", "never", "metres", "now"}


def robot(names: dict[str, str]) -> MockAdapter:
    """The mock robot with the places the questions name, and by those names."""
    r = MockAdapter()
    places, shelves = r.locations, r.shelves
    r.locations = lambda: [replace(p, name=names.get(p.id, p.name)) for p in places() if p.id == "home" or p.id in names]
    r.shelves = lambda: [replace(s, name=names.get("shelf", s.name)) for s in shelves()]
    return r


def start(cfg, names: dict[str, str]) -> tuple[Cockpit, dict[str, str], dict[str, float]]:
    """A cockpit on it; the places' ids by the key the questions use, and how far each is."""
    ck = Cockpit(cfg, robot(names))
    ck.start()
    end = time.monotonic() + 30
    while (ck.map_id is None or not ck.places or ck.robot.get("pose")[1] is None) and time.monotonic() < end:
        time.sleep(0.2)
    x, y = next((SPOT[0] + i / 10, SPOT[1]) for i in range(20) if ck.clear_at(SPOT[0] + i / 10, SPOT[1]))
    spot = ck.own_places.add(ck.map_id, names["spot"], x, y, 0.0)
    ck.places = ck.read_places(ck.map_id)
    _, pose = ck.robot.get("pose")
    ids = {("spot" if p.id == spot.id else p.id): p for p in ck.places}
    return ck, {p.id: k for k, p in ids.items()}, {k: math.hypot(p.x - pose[0], p.y - pose[1]) for k, p in ids.items()}


def as_text(s: P.AssistantStep, keys: dict[str, str]) -> str:
    """A step as the questions write it: "goto printer", "lights front off", "sentry 22:00-06:00"."""
    words = [s.do]
    if s.place:
        words.append(keys.get(s.place, s.place))
    if s.do == "lights":
        words += [s.light or "", "on" if s.on else "off"]
    if s.do in ("move", "check_way") and s.meters:
        words.append("forward" if s.meters > 0 else "back")
    if s.do == "turn" and s.degrees:
        words.append("left" if s.degrees > 0 else "right")
    if s.camera == "back":
        words.append("behind")
    if s.do == "sentry" and s.until:
        words.append(f"{s.start or 'now'}-{s.until}")
    return " ".join(words)


def same_steps(want: list[str], got: list[str]) -> bool:
    if not want:
        return not got
    if got and got[0] == want[0].rstrip("?"):
        return same_steps(want[1:], got[1:])
    return want[0].endswith("?") and same_steps(want[1:], got)


def wrong(q: dict, plan: P.AssistantPlan, keys: dict[str, str], far: dict[str, float], names: dict[str, str]) -> str:
    """What is wrong with a plan, or "" when it is right."""
    if plan.problem:
        return f"{plan.problem} {plan.detail or ''}".strip()
    got = [as_text(s, keys) for s in plan.steps]
    if "steps" in q and not same_steps(q["steps"], got):
        return f"steps {got}"
    for r in q.get("says", []):
        if not re.search(r, plan.reply):
            return f"does not say {r}"
    for r in q.get("never", []):
        if re.search(r, plan.reply):
            return f"says {r}"
    if k := q.get("metres"):
        said = plan.reply
        for n in names.values():  # a number in a place's name is no distance
            said = said.replace(n, "")
        if not any(abs(float(v) - far[k]) < NEAR_M for v in re.findall(r"\d+(?:\.\d+)?", said)):
            return f"does not give {far[k]:.1f} m"
    return ""


def load(path: Path) -> tuple[dict[str, str], list[dict]]:
    d = tomllib.loads(path.read_text())
    names = d["names"]

    def named(v):
        if isinstance(v, list):
            return [named(x) for x in v]
        return re.sub(r"\{([a-z_]+)\}", lambda m: names[m[1]], v)
    out = []
    for q in d["question"]:
        if odd := set(q) - KEYS:
            raise SystemExit(f"{path}: {q.get('ask')}: unknown {', '.join(sorted(odd))}")
        out.append({k: v if k in ("steps", "metres", "now") else named(v) for k, v in q.items()})
    return names, out


def turns(q: dict) -> list[P.AssistantTurn]:
    said = [s.partition(": ")[::2] for s in q.get("said", [])] + [("person", q["ask"])]
    return [P.AssistantTurn(at=time.time() - 20, who=who, text=text) for who, text in said]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--config", type=Path, required=True)
    ap.add_argument("--questions", type=Path, default=Path(__file__).with_suffix(".toml"))
    ap.add_argument("--lang", choices=["zh-TW", "en", "ja"], default="zh-TW", help="the language of the questions")
    ap.add_argument("--times", type=int, default=10, help="how often each is asked")
    ap.add_argument("--only", default="", help="question numbers, comma-separated")
    ap.add_argument("--clock", default="", help="times of the day it takes it for, in turn, comma-separated: 09:10,14:35 (default: the time it is)")
    ap.add_argument("--save", type=Path, help="keep the counts in this file")
    ap.add_argument("--compare", type=Path, help="counts kept earlier, shown next to these")
    args = ap.parse_args()
    names, questions = load(args.questions)
    before = json.loads(args.compare.read_text()) if args.compare else {}
    only = {int(x) for x in args.only.split(",") if x.strip()}
    cfg = config.load(args.config)
    cfg.voice = False
    counts: dict[str, list[int]] = {}
    with tempfile.TemporaryDirectory(prefix="amr-exam-") as tmp:  # nothing is written to the real data folder
        models = Path(cfg.data_dir) / "assistant" / "models.json"  # the models chosen on the page
        cfg.data_dir = Path(tmp)
        if models.is_file():
            (cfg.data_dir / "assistant").mkdir()
            shutil.copy(models, cfg.data_dir / "assistant")
        ck, keys, far = start(cfg, names)
        if clock := [x.strip() for x in args.clock.split(",") if x.strip()]:  # an answer may hang on the minute it is asked in
            real, turn = ck.assistant.context, itertools.cycle(clock)
            ck.assistant.context = lambda: real() | {"time": datetime.now().strftime("%Y-%m-%d (%A) ") + next(turn)}
        told = ck.assistant.context
        try:
            for n, q in enumerate(questions, 1):
                if only and n not in only:
                    continue
                ck.assistant.live = P.AssistantLive(steps=[], at=0, state="planning", turns=turns(q))
                ck.assistant.context = lambda now=q.get("now"): told() | ({"now": now} if now else {})
                t0 = time.monotonic()
                with ThreadPoolExecutor(2) as pool:
                    plans = list(pool.map(lambda _, ask=q["ask"]: ck.assistant.plan(ask, args.lang), range(args.times)))
                bad = Counter((why, p.reply) for p in plans if (why := wrong(q, p, keys, far, names)))
                key = " / ".join([*q.get("said", []), q["ask"]])
                counts[key] = [args.times - bad.total(), args.times]
                was = f" (was {before[key][0]}/{before[key][1]})" if key in before else ""
                print(f"{n:3}. {q['ask']}: {counts[key][0]}/{args.times}{was}  {(time.monotonic() - t0) / args.times:.1f} s", flush=True)
                for (why, reply), k in bad.most_common(3):
                    print(f"       {k}x {why}: {reply}", flush=True)
                if not bad:
                    print(f"       {plans[0].reply} {[as_text(s, keys) for s in plans[0].steps]}", flush=True)
        finally:
            ck.close()
    right, asked = (sum(c[i] for c in counts.values()) for i in (0, 1))
    print(f"\n{right}/{asked} right")
    if args.save:
        args.save.write_text(json.dumps(counts, ensure_ascii=False, indent=1))
    return 0 if right == asked else 1


if __name__ == "__main__":
    sys.exit(main())
