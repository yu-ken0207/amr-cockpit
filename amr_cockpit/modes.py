"""What the assistant may change about a mode for one run, and until when (docs/assistant.md, Only this time).

A change is laid over the kept settings while the run lasts; nothing here writes them. What may be changed is what
the change models in protocol.py have, each with its range: the top speed, keep-out zones, masking, alerts and the
battery it goes home at are not in them, so no model can ask for those.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from annotated_types import Ge, Le
from pydantic import ValidationError

from . import protocol as P

CHANGES: dict[str, type[P.Model]] = {"sentry": P.SentryChange, "guard": P.GuardChange, "guide": P.GuideChange,
                                     "deliver": P.DeliveryChange}
# what a model is told of each
LINES = {
    "sentry": '"areas": [{"place": "<place id>", "every_min": <2 to 240>}] (places seen at least this often), '
              '"walk_min": <1 to 120>, "rest_min": <1 to 240>, "speak": true|false (to people it meets), "say": "<its words>"',
    "guard": '"follow": true|false (turn to keep them in view), "lights": true|false, "speak": true|false',
    "guide": '"lead_m": <0.8 to 3.0, how close behind they walk>, "give_up_s": <10 to 600, waits this long for them>, '
             '"after": "start|home|stay", "speak": true|false',
    "deliver": '"message": "<said there>", "wait_s": <10 to 3600>, "remind_s": <0 to 600, says it again this often>',
}


def fit(do: str, raw: dict) -> tuple[dict, list[str]]:
    """A model's `change` for a mode: what of it may be changed, a number out of range at the nearest end, and the
    names of what may not."""
    kind = CHANGES.get(do)
    if kind is None:
        return {}, list(raw)
    out, bad = {}, [k for k in raw if k not in kind.model_fields]
    for key, value in raw.items():
        if key in bad or value is None:
            continue
        value = _near(kind, key, value)
        if key == "areas" and isinstance(value, list):
            value = [{k: _near(P.SentryAreaOnce, k, v) for k, v in a.items()} if isinstance(a, dict) else a for a in value]
        try:
            out |= kind.model_validate({key: value}).model_dump(exclude_none=True, exclude_unset=True)
        except ValidationError:
            bad.append(key)
    return out, bad


def _near(kind: type[P.Model], key: str, value):
    """A number out of its range, at the nearest end."""
    if key in kind.model_fields and isinstance(value, (int, float)) and not isinstance(value, bool):
        for m in kind.model_fields[key].metadata:
            value = max(value, m.ge) if isinstance(m, Ge) else min(value, m.le) if isinstance(m, Le) else value
    return value


def apply(settings, change: P.Model | None):
    """The settings with this run's change laid over them; the ones given are not touched."""
    if change is None:
        return settings
    given = {k: v for k, v in change.model_dump(exclude_none=True).items() if k in type(settings).model_fields}
    return settings.model_copy(update=given)


def changed(settings, change: P.Model | None) -> list[P.ChangedSetting]:
    """What is different this time, with what it is otherwise, for the page."""
    if change is None:
        return []
    return [P.ChangedSetting(key=k, now=v, was=was) for k, v in change.model_dump(exclude_none=True).items()
            if k in type(settings).model_fields and (was := getattr(settings, k)) != v]


def next_time(hhmm: str, after: float) -> float:
    """The next time the clock says `hhmm` after `after`."""
    d = datetime.fromtimestamp(after)
    at = d.replace(hour=int(hhmm[:2]), minute=int(hhmm[3:]), second=0, microsecond=0)
    return (at if at.timestamp() > after else at + timedelta(days=1)).timestamp()
