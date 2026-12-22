"""`amr-cockpit --check-commands`: try the language model on this robot's own places before trusting it
(docs/assistant.md, Checking the model).

A model may put another place in for one it was not given ("the meeting room" became a shelf's home once), or
another action for one the robot does not have, and a new model or a new place can change that. This asks the
planning model to plan sentences made from the robot's saved places, routes and actions, each with the steps it
should get, and says which came out wrong. Nothing is driven: it only plans. Sentences of your own can be added
from a file, one a line; those are shown, not judged.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import actions
from . import protocol as P
from .assistant import Assistant, PlaceNotes
from .models import Model, Models

NOW = "battery 80%, on its dock, charging"  # the robot as the model is told it is

# (sentence, the steps it should get); {p} a place's name, {r} a route's, {x} a place the robot does not have
SENTENCES = {
    "zh-TW": {"place": "去{p}拍一張照再回來", "route": "執行一次{r}", "home": "回充電座", "unknown": "去{x}",
              "question": "現在電量多少？", "x": "頂樓停機坪", "cannot": "把桌上的杯子拿起來"},
    "en": {"place": "Go to {p}, take a photo and come back", "route": "Run {r} once", "home": "Go back and charge",
           "unknown": "Go to {x}", "question": "How much battery is left?", "x": "the rooftop helipad",
           "cannot": "Pick up the cup on the desk"},
    "ja": {"place": "{p}に行って写真を撮って戻って", "route": "{r}を一回実行して", "home": "充電に戻って",
           "unknown": "{x}に行って", "question": "バッテリーはあと何パーセント？", "x": "屋上のヘリポート",
           "cannot": "机の上のコップを持ち上げて"},
}


@dataclass
class Case:
    text: str
    want: list[tuple[str, str]] | None  # (do, place or route id); [] nothing to run; None: not judged


@dataclass
class Result:
    case: Case
    plan: P.AssistantPlan

    @property
    def got(self) -> list[tuple[str, str]]:
        return [(s.do, s.place or s.route or "") for s in self.plan.steps]

    @property
    def ok(self) -> bool | None:
        return None if self.case.want is None else self.got == self.case.want


def cases(places: list, routes: list, lang: str, own: list[str] = (), dos: set | None = None) -> list[Case]:
    """Sentences for each saved place and route, going home, a place it does not have, something no action does and
    a question; only those its actions (`dos`) allow."""
    s = SENTENCES.get(lang, SENTENCES["en"])
    dos = dos if dos is not None else {"goto", "photo", "home", "patrol"}
    back = [("home", "")] if "home" in dos else []
    out = [Case(s["place"].format(p=name), [("goto", pid), ("photo", ""), *back]) for pid, name in places
           if {"goto", "photo"} <= dos]
    out += [Case(s["route"].format(r=name), [("patrol", rid)]) for rid, name in routes if "patrol" in dos]
    out += [Case(s["home"], back)] if back else []
    out += [Case(s["unknown"].format(x=s["x"]), []), Case(s["cannot"], []), Case(s["question"], [])]
    return out + [Case(text, None) for text in own]


def own_sentences(path: Path) -> list[str]:
    """One sentence a line; blank lines and lines starting with # left out."""
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def run(assistant: Assistant, todo: list[Case], lang: str, say=print) -> list[Result]:
    results = []
    for case in todo:
        result = Result(case, assistant.plan(case.text, lang))
        results.append(result)
        say(line(result))
    return results


def line(r: Result) -> str:
    mark = {True: "OK   ", False: "WRONG", None: "-    "}[r.ok]
    steps = ", ".join(f"{do} {what}".strip() for do, what in r.got) or "(none)"
    why = f" [{r.plan.problem}]" if r.plan.problem else ""
    want = "" if r.ok in (True, None) else "   wanted: " + (", ".join(f"{d} {w}".strip() for d, w in r.case.want) or "(none)")
    return f"{mark} {r.case.text}\n      steps: {steps}{why}   reply: {r.plan.reply}{want}"


def check(cfg, robot, places: list, routes: list, lang: str, own: Path | None, say=print) -> int:
    """0 when every judged sentence got its steps, 1 when one did not, 2 without a model to ask."""
    models = Models(cfg.data_dir, Model(cfg.assistant_url, cfg.assistant_model, cfg.assistant_key, cfg.assistant_extra,
                                        cfg.assistant_fallback) if cfg.assistant_url and cfg.assistant_model else None,
                    decide=cfg.assistant_decide, look=cfg.assistant_look, planner=cfg.assistant_planner,
                    limits=getattr(cfg, "assistant_limits", {}))
    if not models.ready:
        say("No model to check: set url and model under [assistant] or in Settings › Models (docs/assistant.md).")
        return 2
    ctx = actions.context(robot, cfg.robot_name, models.can_look(), places, routes,
                          robot.shelves() if "shelves" in robot.features else [], PlaceNotes(cfg.data_dir).all(), NOW)
    assistant = Assistant(models, lambda *_: None, lambda: ctx, cfg.data_dir)
    plan = models.settings()
    say(f"{'claude' if plan.planner == 'claude' else plan.plan.model}: {len(ctx['places'])} places, "
        f"{len(ctx['routes'])} routes, {len(ctx['dos'])} actions")
    todo = cases([(i, n) for i, n, _ in ctx["places"]], ctx["routes"], lang, own_sentences(own) if own else [],
                 set(ctx["dos"]))
    results = run(assistant, todo, lang, say)
    wrong = [r for r in results if r.ok is False]
    judged = [r for r in results if r.ok is not None]
    say(f"{len(judged) - len(wrong)} of {len(judged)} right" + (f"; wrong: {len(wrong)}" if wrong else ""))
    return 1 if wrong else 0
