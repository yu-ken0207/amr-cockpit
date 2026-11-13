"""What patrols watch for and how they react, and where alerts go (docs/patrol-v2.md).

Stored on the server: data/patrol/settings.json for the events and the message options, and the Discord webhook
URL in its own file, readable by this user only, since it lets anyone post to the channel. The page never gets
the URL back, only its last characters.
"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

from .protocol import CompareSettings, DiscordSettings, PatrolEventType, PatrolSettings, PatrolSettingsUpdate

DEFAULT_EVENTS = [
    PatrolEventType(id="person_down", look_for="someone lying on the floor", live=True, severity="high",
                    reaction="look_closer", discord=True, builtin=True),
    PatrolEventType(id="smoke_fire", look_for="smoke or flames", live=True, severity="high",
                    reaction="look_closer", discord=True, builtin=True),
    PatrolEventType(id="new_object", look_for="something new in the way", severity="medium", discord=True,
                    builtin=True),
    PatrolEventType(id="gone", look_for="something that was there is gone", severity="low", builtin=True),
    PatrolEventType(id="door_open", look_for="a door left open", severity="medium", builtin=True),
    PatrolEventType(id="after_hours", look_for="somebody there after hours", severity="low", builtin=True),
    PatrolEventType(id="check_failed", look_for="a stop's check not as it should be (door, window, lights, nobody)",
                    live=True, severity="medium", discord=True, builtin=True),
]
BUILTIN = {e.id: e for e in DEFAULT_EVENTS}
END_ONLY = {"gone"}  # found from the whole run's lidar: reported when the run ends (compare.LiveShape says why)
WEBHOOK = re.compile(r"^https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+$")


class SettingsError(ValueError):
    pass


class PatrolSettingsStore:
    def __init__(self, data_dir: Path):
        self.dir = data_dir / "patrol"
        self.path = self.dir / "settings.json"
        self.secret = self.dir / "discord_webhook"
        self.lock = threading.Lock()

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def events(self) -> list[PatrolEventType]:
        """Built-in events (with the user's choices) first, then the user's own, in the order they were added."""
        saved = {e["id"]: e for e in self._load().get("events", []) if isinstance(e, dict) and e.get("id")}
        out = []
        for d in DEFAULT_EVENTS:
            mine = saved.pop(d.id, {})
            chosen = {k: mine[k] for k in ("live", "severity", "reaction", "discord") if k in mine
                      and not (k == "live" and d.id in END_ONLY)}
            out.append(d.model_copy(update=chosen))
        for e in saved.values():
            try:
                out.append(PatrolEventType.model_validate({**e, "builtin": False}))
            except ValueError:
                continue
        return out

    def event(self, event_id: str | None) -> PatrolEventType | None:
        return next((e for e in self.events() if e.id == event_id), None) if event_id else None

    def webhook(self) -> str | None:
        try:
            return self.secret.read_text(encoding="utf-8").strip() or None
        except OSError:
            return None

    def get(self) -> PatrolSettings:
        raw = self._load().get("discord", {})
        hook = self.webhook()
        discord = DiscordSettings(webhook_set=hook is not None, webhook_hint=hook[-4:] if hook else "",
                                  **{k: raw[k] for k in ("mention", "link", "summary", "foreign", "language") if k in raw})
        return PatrolSettings(events=self.events(), discord=discord, compare=self.compare())

    def compare(self) -> CompareSettings:
        try:
            return CompareSettings.model_validate(self._load().get("compare", {}))
        except ValueError:
            return CompareSettings()

    def update(self, u: PatrolSettingsUpdate) -> PatrolSettings:
        ids = [e.id for e in u.events]
        if len(ids) != len(set(ids)):
            raise SettingsError("event ids repeat")
        events = []
        for e in u.events:
            if e.id in BUILTIN:  # the user sets how it reacts, not what it is
                events.append({"id": e.id, "live": e.live and e.id not in END_ONLY, "severity": e.severity,
                               "reaction": e.reaction, "discord": e.discord})
            elif not e.name.strip() or not e.look_for.strip():
                raise SettingsError("a new event needs a name and what to look for")
            else:
                events.append(e.model_copy(update={"builtin": False}).model_dump())
        if u.webhook and not WEBHOOK.match(u.webhook.strip()):
            raise SettingsError("not a Discord webhook URL")
        if u.link and not re.match(r"^https?://", u.link):
            raise SettingsError("the link must start with http:// or https://")
        compare = (u.compare or self.compare()).model_dump()
        with self.lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            doc = {"events": events, "discord": {"mention": u.mention, "link": u.link.rstrip("/"), "summary": u.summary,
                                                 "foreign": u.foreign, "language": u.language}, "compare": compare}
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
            if u.webhook == "":
                self.secret.unlink(missing_ok=True)
            elif u.webhook:
                fd = os.open(self.secret, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(u.webhook.strip())
        return self.get()
