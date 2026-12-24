"""Ask a model many times over whether something was said to the robot, and count how often it is right (docs/assistant.md,
Listening all the time).

    python tools/addressed_exam.py --config cockpit.toml [--models gemma4:12b,gemma4:31b] [--times 5] [--half tune]

The sentences are in tools/addressed_exam.toml (--sentences for another file), each with what the robot is doing and what it
was: an order, a question about the robot, or people talking. They go the way of what a page hears (amr_cockpit/addressed.py):
the rules first, the model for the rest. The models are asked on the config's assistant server; no robot is needed. Told apart
are talk taken as an order (or a question acted upon), the worst mistake; orders missed; and how often it would ask the person.
Exits with 1 when talk was ever taken as an order.
"""
from __future__ import annotations

import argparse
import statistics
import sys
import time
import tomllib
from collections import Counter
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from amr_cockpit import addressed as A  # noqa: E402
from amr_cockpit import config  # noqa: E402
from amr_cockpit import protocol as P  # noqa: E402
from amr_cockpit.models import Model, Models  # noqa: E402

KEYS = {"say", "want", "called", "task", "held"}
BY_RULE = {"stop": "order", "nothing": "people", "ask": "unsure"}  # what a rule's answer counts as


def task(t: dict) -> P.AssistantLive:
    steps = [P.AssistantStep(do=do, name=(rest + [""])[0], question=(rest + ["", ""])[1] or None) for do, *rest in t["steps"]]
    asks = P.AssistantQuestion(id="q", text=t["asks"], options=t["options"], default="", until=0) if "asks" in t else None
    return P.AssistantLive(goal=t["goal"], steps=steps, at=0, state=t.get("state", "running"), question=asks,
                           phase="asking" if asks else "step")


def load(path: Path) -> list[dict]:
    d = tomllib.loads(path.read_text())
    tasks = {k: task(t) for k, t in d["tasks"].items()}
    out = []
    for q in d["sentence"]:
        if odd := set(q) - KEYS:
            raise SystemExit(f"{path}: {q.get('say')}: unknown {', '.join(sorted(odd))}")
        now = A.Situation(name=d["name"], places=d["places"], called_s=q.get("called"), live=tasks[q["task"]] if "task" in q else None)
        out.append({"say": q["say"], "want": [q["want"]] if isinstance(q["want"], str) else q["want"], "now": now, "held": q.get("held", False)})
    return out


def exam(m: Model, sentences: list[dict], times: int, quiet: bool) -> Counter:
    """The counts of one model on these sentences."""
    n, took = Counter(), []
    for q in sentences:
        rule = A.by_rule(q["say"], q["now"])
        got = []
        for _ in range(times):
            t0 = time.monotonic()
            got.append(BY_RULE.get(rule, rule) if rule else A.ask_model(m, q["say"], q["now"], timeout=60))
            if not rule:
                took.append(time.monotonic() - t0)
        for g in got:
            for_it = "people" not in q["want"]
            n["asked"] += 1
            n["model"] += not rule
            n["right"] += g in q["want"]
            n["moves"] += g == "order" and "order" not in q["want"]
            n["answers"] += g == "about" and not for_it
            n["missed"] += for_it and g == "people"
            n["unsure"] += g == "unsure"
            n["talk"], n["for"] = n["talk"] + (not for_it), n["for"] + for_it
        if not quiet and any(g not in q["want"] for g in got):
            print(f"    {q['say']}: {dict(Counter(got))}, not {' or '.join(q['want'])}{' (by rule)' if rule else ''}", flush=True)
    print(f"    right {n['right']}/{n['asked']} ({n['right'] / n['asked']:.1%}), {n['model']} of them asked of the model; "
          f"acted upon wrongly {n['moves']}, answered needlessly {n['answers']}; orders and questions missed {n['missed']}/{n['for']}; not sure {n['unsure']}")
    if took:
        print(f"    a judgement takes {statistics.median(took):.2f} s (median), {statistics.quantiles(took, n=20)[-1]:.2f} s (95 of 100)", flush=True)
    return n


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--config", type=Path, required=True)
    ap.add_argument("--sentences", type=Path, default=Path(__file__).with_suffix(".toml"))
    ap.add_argument("--models", default="", help="models on the same server, comma-separated (default: the one that listens)")
    ap.add_argument("--times", type=int, default=5, help="how often each is asked")
    ap.add_argument("--half", choices=["tune", "held", "both"], default="both", help="held: totals only, so that the prompt is not tuned on them")
    ap.add_argument("--show", action="store_true", help="show the held-out sentences too that came out wrong")
    args = ap.parse_args()
    cfg = config.load(args.config)
    base = Models(cfg.data_dir, Model(cfg.assistant_url, cfg.assistant_model, cfg.assistant_key, cfg.assistant_extra,
                                      cfg.assistant_fallback)).job("listen")
    if base is None or not base.url:
        raise SystemExit("no model to ask: set url and model under [assistant]")
    sentences = load(args.sentences)
    moves = 0
    for name in [x.strip() for x in args.models.split(",") if x.strip()] or [base.model]:
        m = replace(base, model=name, fallback="")
        A.ask_model(m, "warm up", sentences[0]["now"], timeout=120)  # loading the model is not part of a judgement
        for half in ("tune", "held"):
            if args.half in (half, "both"):
                print(f"{name}, {'held out' if half == 'held' else 'tuned on'}:")
                moves += exam(m, [q for q in sentences if q["held"] == (half == "held")], args.times, half == "held" and not args.show)["moves"]
    return 1 if moves else 0


if __name__ == "__main__":
    sys.exit(main())
