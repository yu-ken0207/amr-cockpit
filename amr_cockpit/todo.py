"""The list of a task with two or more things to do (docs/assistant.md, The list): what each came to, and what showed it.

The planning model names the things and marks its steps with the number of the one they are for. What is on the list
is then kept here and not by a model: a thing is done when the last step for it went well, with that step's words,
photo and time; a model may say so only where a step for it did go well, and may give one up only with a reason. The
task is not over while a thing has no result (assistant.py asks once more, and what is still open is marked not done).
"""
from __future__ import annotations

import json
import time

from . import protocol as P

MOST = 40  # things on a list
STEPS_EACH, ASKS_EACH = 6, 4  # steps and model calls a thing may take before the task's own limits count (AssistantLimits)
TRIES = 2  # times a way may fail before the thing at its end is given up and the next begun

Reports = list[tuple[P.AssistantStep, P.StepReport]]

PLAN_LIST = """
Give also "items": when they ask for two or more things, each as one short line in {language}, in the order to do them, with where
("Read the sign at the printer"); [] when it is one thing. Going there, coming back and telling the answers are no items of their
own (when all they ask is to go to several places, each place is one; one only passed on the way, 經過, is "via" as ever, and no item): at the end you are asked once more, and then tell what was found from the list, so plan no "speak" and no "ask" for that. Every step
for an item, the way to it as well, has "item": its number, counted from 1. Do everything at one place before going on to the next.
With items there may be up to {each} steps for each of them."""

DECIDE_LIST = """
{list}
When nothing about the rest of the plan changes, which is most often so, answer only {{"reply": "...", "same": true}}, without "steps": it goes on as
planned, and a thing whose steps are done is marked so by itself. Every step you give for a thing has "item": the number of that thing on the list, the
same for all its steps. Give in the JSON also, when there is something to change:
"items": what changes on the list, [] for nothing: {{"item": 2, "state": "ok", "result": "<short: what was found or done>"}} only when a step for
it showed or did it; "failed" with why, when it was tried and does not work; "dropped" with why, when they no longer want it or what it
depended on is not so; {{"add": "<one short line>"}} for a new thing they ask for, which gets the number {next}; two places are two things, each added.
What cannot be made out in a picture, or is small and was seen from afar: approach it once and look again; still not: "failed", and on to the next. A way that is
blocked: once more after a short wait, then "failed" and on to the next. One thing that fails never ends the others. Give no "done": true
while a thing has no result."""
NO_LIST = "The task has no list yet: all it has is one thing, number 1: {goal}"

OPEN = """
[These have no result, and your answer has no step for them: {open}. Give the whole JSON again, with their steps, or in "items" what
came of them and why.]"""
CLOSED = """
[Nothing on the list is open: what they no longer want is not done again. No steps now: only "done": true and the answer in "reply".]"""
CLOSING = """
[Every step of the plan has been done. If a thing on the list has no result and can still be done, give its steps. Otherwise give "done": true
and in "reply" the answer to all they asked: what came of each thing, by its place or name, and what could not be done and why.
Say what was found itself (the number, who, what), never only that it was done. Leave out what they no longer wanted.
Nothing else, and nothing that is not on the list or in the reports.]"""


def named(doc: dict) -> list[P.AssistantItem]:
    """The list of a plan; one thing is no list."""
    raw = doc.get("items")
    lines = [str(x.get("what") or x.get("item") or "") if isinstance(x, dict) else str(x) for x in raw] if isinstance(raw, list) else []
    lines = [x.strip()[:200] for x in lines if x.strip()][:MOST]
    return [P.AssistantItem(what=x) for x in lines] if len(lines) > 1 else []


def told(items: list[P.AssistantItem], goal: str) -> str:
    """What the decision model is told of the list."""
    if not items:
        return DECIDE_LIST.format(list=NO_LIST.format(goal=goal), next=2)
    lines = [f'{n}. [{"no result yet" if i.state == "todo" else i.state}] {i.what}' + (f": {i.result or i.reason}" if i.result or i.reason else "")
             for n, i in enumerate(items, 1)]
    return DECIDE_LIST.format(list="The list of what they asked for:\n" + "\n".join(lines), next=len(items) + 1)


def numbered(steps: list[P.AssistantStep], items: list[P.AssistantItem]) -> list[P.AssistantStep]:
    """A step for a thing that is not on the list is for the last one: a model that adds a thing goes on counting with each step."""
    return [s.model_copy(update={"item": len(items) or None}) if s.item and s.item > len(items) else s for s in steps]


def without_step(items: list[P.AssistantItem], ahead: list[P.AssistantStep]) -> list[int]:
    """The numbers of what has no result and no step ahead for it."""
    planned = {s.item for s in ahead}
    return [n for n, i in enumerate(items, 1) if i.state == "todo" and n not in planned]


def changed(items: list[P.AssistantItem], answer: str, reports: Reports, goal: str) -> list[P.AssistantItem]:
    """The list after what a model's answer says of it. "ok" counts only where a step for the thing went well, "failed" and
    "dropped" only with a reason."""
    try:
        said = json.loads(answer).get("items")
    except (ValueError, AttributeError):
        return items
    out = list(items)
    for c in said if isinstance(said, list) else []:
        if not isinstance(c, dict):
            continue
        if what := str(c.get("add") or "").strip():
            out = out or [P.AssistantItem(what=goal[:200])]
            if len(out) < MOST and what not in (i.what for i in out):
                out.append(P.AssistantItem(what=what[:200]))
            continue
        n, state, result = c.get("item"), c.get("state"), str(c.get("result") or "").strip()[:300]
        if not isinstance(n, int) or not 1 <= n <= len(out):
            continue
        if state == "ok" and (shown := _shown(n, reports)):
            out[n - 1] = _with(out[n - 1], shown, "ok", result)
        elif state in ("failed", "dropped") and result:
            rep = next((r for s, r in reversed(reports) if s.item == n), None)
            out[n - 1] = out[n - 1].model_copy(update={"state": state, "result": result, "reason": "", "at": time.time(),
                                                       "photo": rep.photo if rep else None})
    return out


def _shown(n: int, reports: Reports) -> P.StepReport | None:
    """The latest step that went well for thing `n`, one that brought something before one that did not; a model may have left the number out."""
    good = [r for s, r in reports if s.item == n and r.result == "ok"] or [r for s, r in reports if s.item is None and r.result == "ok"]
    return next((r for r in reversed(good) if r.photo or r.found), good[-1] if good else None)


def _with(item: P.AssistantItem, rep: P.StepReport, state: str, result: str = "") -> P.AssistantItem:
    return item.model_copy(update={"state": state, "result": result or rep.note[:300], "photo": rep.photo or item.photo,
                                   "reason": rep.reason[:40] if state == "failed" else "", "at": time.time()})


def settled(items: list[P.AssistantItem], ahead: list[P.AssistantStep], reports: Reports, decided: bool) -> list[P.AssistantItem]:
    """The list with what the steps so far came to. A thing with a step ahead is open (again); one without is done when its last
    step went well. When that did not, it has failed once the decision model has seen that and gave no more steps for it."""
    planned = {s.item for s in ahead if s.do != "home"}
    out = []
    for n, item in enumerate(items, 1):
        mine = [r for s, r in reports if s.item == n]
        if n in planned:
            item = item.model_copy(update={"state": "todo"}) if item.state != "todo" else item
        elif item.state == "todo" and mine and mine[-1].result == "ok":
            item = _with(item, _shown(n, reports) or mine[-1], "ok")
        elif item.state == "todo" and mine and decided:
            item = _with(item, mine[-1], "failed")
        out.append(item)
    return out


def told_plainly(items: list[P.AssistantItem]) -> str:
    """What came of the list, without a model."""
    return "\n".join(f"{i.what}: {i.result or i.state}" for i in items if i.state in ("ok", "failed"))


def given_up(items: list[P.AssistantItem], n: int, rep: P.StepReport) -> list[P.AssistantItem]:
    return [_with(i, rep, "failed") if k == n else i for k, i in enumerate(items, 1)]


def over(items: list[P.AssistantItem]) -> list[P.AssistantItem]:
    """The task has ended: what has no result was not done."""
    return [i.model_copy(update={"state": "undone"}) if i.state == "todo" else i for i in items]
