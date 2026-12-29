"""The assistant's conversations and what it was asked to remember (docs/assistant.md, Conversations).

Everybody shares them. Each is a JSON file under data/assistant/chats/, written as it grows, and kept for 90 days after
its last line unless pinned. A sentence after 4 quiet hours starts a new one. They are only words: opening an old one
never makes the robot carry on with what was done in it.
"""
from __future__ import annotations

import io
import json
import re
import threading
import time
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

from . import protocol as P

NEW_AFTER_S = 4 * 3600.0
KEEP_DAYS = 90
GONE_KEEP_S = 86400.0  # a deleted one can be put back this long
TITLE_LEN = 24
TURNS_MAX = 2000  # lines of one conversation; the oldest go
NEW = "new"  # as a conversation's id in a message: start one
ID = re.compile(r"[0-9a-f]{12}")
MEMORY_MAX = 60
MODEL_CHARS = 6000  # what goes to a model of a conversation, at most
SUM_UP_AT = 5000  # characters not summed up yet at which the older part is
SUM_LEAVES = 12  # the latest lines stay as they are
OLD_S = 900.0  # a line older than this goes to the model with its time


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


class Chats:
    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "assistant" / "chats"
        self.lock = threading.RLock()
        self.rev = 1  # changes with every change: the pages load again
        self._all: dict[str, P.AssistantChat] = {}
        for f in self.dir.glob("*.json") if self.dir.is_dir() else []:
            try:
                c = P.AssistantChat.model_validate_json(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            c.turns = [t.model_copy(update={"plan": t.plan.model_copy(update={"state": "stopped", "why": "restarted"})})
                       if t.plan and t.plan.state in ("proposed", "running") else t for t in c.turns]  # nothing carries on
            self._all[c.id] = c
        self.prune()

    # ---------- which one ----------
    def get(self, cid: str) -> P.AssistantChat | None:
        c = self._all.get(cid)
        return c if c is not None and not c.deleted else None

    def now(self) -> str:
        """The conversation going on; "" when the next sentence starts one."""
        with self.lock:
            live = [c for c in self._all.values() if not c.deleted]
            last = max(live, key=lambda c: c.at, default=None)
            return last.id if last is not None and time.time() - last.at < NEW_AFTER_S else ""

    def new(self) -> str:
        with self.lock:
            for c in [c for c in self._all.values() if not c.turns]:  # one opened and left empty
                del self._all[c.id]
            c = P.AssistantChat(id=uuid.uuid4().hex[:12], made=time.time(), at=time.time())
            self._all[c.id] = c
            self.rev += 1
            return c.id

    def pick(self, cid: str = "", opened: bool = False) -> str:
        """The conversation a sentence belongs to. `cid`: the one on the page, `opened` when somebody chose it, however old."""
        with self.lock:
            c = self.get(cid) if cid != NEW else None
            if c is not None and (opened or time.time() - c.at < NEW_AFTER_S):
                return c.id
            return (self.now() if not cid else "") or self.new()

    # ---------- its lines ----------
    def add(self, cid: str, turn: P.AssistantTurn, seen: bool = True) -> P.AssistantTurn:
        with self.lock:
            c = self._all[cid]
            turn = turn.model_copy(update={"id": c.turns[-1].id + 1 if c.turns else 1})
            c.turns = [*c.turns, turn][-TURNS_MAX:]
            c.at = turn.at
            if not c.title and turn.who == "person":
                c.title = _title(turn.text)
            c.unread = c.unread or not seen
            self._keep(c)
        return turn

    def change(self, cid: str, tid: int, **what) -> None:
        with self.lock:
            if (c := self._all.get(cid)) is not None:
                c.turns = [t.model_copy(update=what) if t.id == tid else t for t in c.turns]
                self._keep(c)

    def name_by(self, cid: str, tid: int) -> None:
        """The first task asked for in it is its title, unless somebody gave it one."""
        with self.lock:
            if (c := self._all.get(cid)) is None or any(t.plan for t in c.turns):
                return
            first, task = next((t for t in c.turns if t.who == "person"), None), next((t for t in c.turns if t.id == tid), None)
            if first is not None and task is not None and c.title == _title(first.text):
                c.title = _title(task.text)
                self._keep(c)

    def replace_from(self, cid: str, tid: int) -> None:
        """A sentence is said another way: it and what came of it stay to read, and no model is told of them again."""
        with self.lock:
            if (c := self._all.get(cid)) is not None:
                c.turns = [t.model_copy(update={"replaced": True}) if t.id >= tid else t for t in c.turns]
                self._keep(c)

    def update(self, cid: str, **what) -> P.AssistantChat | None:
        with self.lock:
            if (c := self._all.get(cid)) is None:
                return None
            for k, v in what.items():
                setattr(c, k, v)
            self._keep(c)
            return c

    def _keep(self, c: P.AssistantChat) -> None:
        self.rev += 1
        if c.turns:
            _write(self.dir / f"{c.id}.json", c.model_dump_json(exclude_defaults=True))

    def ids(self) -> list[str]:
        with self.lock:
            return [c.id for c in self._all.values() if not c.deleted]

    def tasks(self) -> set[str]:
        """The tasks whose photos a conversation shows."""
        with self.lock:
            return {p.split("/")[0] for c in self._all.values() for t in c.turns for p in shots(t)}

    def prune(self, now: float | None = None) -> None:
        now = now or time.time()
        with self.lock:
            for c in list(self._all.values()):
                if (c.deleted and now - c.deleted > GONE_KEEP_S) or (not c.pinned and now - c.at > KEEP_DAYS * 86400):
                    del self._all[c.id]
                    (self.dir / f"{c.id}.json").unlink(missing_ok=True)

    # ---------- the list ----------
    def listing(self, query: str = "", live: P.AssistantLive | None = None) -> list[P.AssistantChatInfo]:
        """The latest first, the pinned before them. `query`: only those with it in the title or a line, and where."""
        want, out = query.strip().casefold(), []
        with self.lock:
            for c in sorted(self._all.values(), key=lambda c: (not c.pinned, -c.at)):
                if c.deleted or not c.turns:
                    continue
                found = ""
                if want and want not in c.title.casefold():
                    line = next((t.text for t in reversed(c.turns) if want in t.text.casefold()), None)
                    if line is None:
                        continue
                    at = line.casefold().index(want)
                    found = ("…" if at > 12 else "") + line[max(0, at - 12):at + 40].replace("\n", " ")
                out.append(P.AssistantChatInfo(id=c.id, title=c.title, at=c.at, pinned=c.pinned, found=found, tag=_tag(c, live),
                                               by=list(dict.fromkeys(t.by for t in c.turns if t.who == "person" and t.by))))
        return out

    def export(self, cid: str, photos: Path) -> bytes | None:
        """A zip with the conversation as Markdown and its photos."""
        if (c := self.get(cid)) is None:
            return None
        out, lines = io.BytesIO(), [f"# {c.title}", ""]
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for t in c.turns:
                lines.append(f"**{t.by or ('person' if t.who == 'person' else 'assistant')}** {datetime.fromtimestamp(t.at):%Y-%m-%d %H:%M}"
                             + (" (changed later)" if t.replaced else ""))
                lines += ["", t.text, ""]
                for shot in shots(t):
                    if not (f := photos / shot).is_file():
                        continue
                    name = "photos/" + shot.replace("/", "-")
                    if name not in z.namelist():
                        z.write(f, name)
                    lines += [f"![]({name})", ""]
                if t.plan:
                    lines += [*(f"- {did(s)}" for s in t.plan.steps), ""]
            z.writestr("conversation.md", "\n".join(lines))
        return out.getvalue()


def _title(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= TITLE_LEN else line[:TITLE_LEN] + "…"


def _tag(c: P.AssistantChat, live: P.AssistantLive | None) -> str:
    if live is not None and live.chat == c.id:
        if live.state == "proposed" or (live.state == "running" and (live.hold is not None or live.phase in ("asking", "waiting_start", "held"))):
            return "waiting"
        if live.state in ("running", "planning"):
            return "running"
    return "waiting" if c.turns and c.turns[-1].remember_state == "asked" and c.unread else "new" if c.unread else ""


def did(s: P.AssistantStep) -> str:
    return " ".join(x for x in (s.do, s.name or s.place or s.what or s.shelf or "", s.status, s.reason) if x)


# ---------- what a model is told of a conversation ----------
def photos(turns: list[P.AssistantTurn]) -> list[str]:
    """The conversation's photos in order: "the second photo" is photos[1]."""
    return [p for t in turns if not t.replaced for p in shots(t)]


def shots(t: P.AssistantTurn) -> list[str]:
    return t.photos or ([t.photo] if t.photo else [])


def last_said(turns: list[P.AssistantTurn]) -> int | None:
    """The number of the last sentence somebody said: the one that can be said another way."""
    return next((t.id for t in reversed(turns) if t.who == "person" and not t.replaced), None)


def for_model(turns: list[P.AssistantTurn], summary: str = "", summed: int = 0, chars: int = MODEL_CHARS) -> str:
    """The conversation as lines, the oldest first: what was summed up, then the rest, as much as fits."""
    now, n, lines = time.time(), 0, []
    for t in turns:
        if t.replaced:
            continue
        kept = len(shots(t))
        n += kept
        if t.id and t.id <= summed:
            continue
        when = f" ({datetime.fromtimestamp(t.at):%m-%d %H:%M})" if now - t.at > OLD_S else ""
        shot = f" [photos {n - kept + 1} to {n}, in that order]" if kept > 1 else (
            f" [photo {n}{', sent by them' if t.uploaded else ''}{': ' + t.about if t.about else ''}]" if t.photo else "")
        lines.append(f"{'they' if t.who == 'person' else 'you'}{when}: {t.text[:300]}{shot}")
        if t.plan and t.plan.state != "proposed":
            lines.append(f"[done then, {t.plan.state}: {'; '.join(did(s) for s in t.plan.steps)[:300]}]")
    out: list[str] = []
    for line in reversed(lines):
        if sum(map(len, out)) + len(line) > chars:
            break
        out.append(line)
    return "\n".join([*([f"[Before that, summed up: {summary}]"] if summary else []), *reversed(out)])


def to_sum_up(c: P.AssistantChat) -> tuple[list[P.AssistantTurn], int] | None:
    """The older lines when what goes to the models has grown long, and the last of them; None while it has not."""
    left = [t for t in c.turns if t.id > c.summed and not t.replaced]
    if len(left) <= SUM_LEAVES + 4 or sum(min(len(t.text), 300) + 20 for t in left) < SUM_UP_AT:
        return None
    old = left[:-SUM_LEAVES]
    return old, old[-1].id


# ---------- lists kept by hand ----------
class _List:
    """A small list in one JSON file."""

    def __init__(self, path: Path, kind, most: int):
        self.path, self.kind, self.most, self.lock = path, kind, most, threading.Lock()

    def all(self) -> list:
        try:
            return [self.kind.model_validate(x) for x in json.loads(self.path.read_text(encoding="utf-8"))]
        except (OSError, ValueError, TypeError):
            return []

    def _save(self, items: list) -> None:
        _write(self.path, json.dumps([x.model_dump() for x in items], ensure_ascii=False, indent=1))

    def remove(self, iid: str) -> bool:
        with self.lock:
            items = self.all()
            left = [x for x in items if x.id != iid]
            if len(left) < len(items):
                self._save(left)
            return len(left) < len(items)


class Memory(_List):
    """What people asked the assistant to remember, given to its models with every sentence."""

    def __init__(self, data_dir: Path):
        super().__init__(Path(data_dir) / "assistant" / "memory.json", P.AssistantMemory, MEMORY_MAX)

    def put(self, text: str, by: str, iid: str = "") -> P.AssistantMemory | None:
        """Keep a line, or change the one `iid`. None when there is no room, or no such line."""
        text = " ".join(text.split())[:200]
        with self.lock:
            items = self.all()
            if not text or (iid and all(x.id != iid for x in items)):
                return None
            if not iid and (same := next((x for x in items if x.text.casefold() == text.casefold()), None)):
                return same
            if not iid and len(items) >= self.most:
                return None
            new = P.AssistantMemory(id=iid or uuid.uuid4().hex[:8], text=text, by=by, at=time.time())
            self._save([new if x.id == iid else x for x in items] if iid else [new, *items])
            return new


class Shortcuts(_List):
    """The commands people made themselves: a name for a sentence they say often (docs/assistant.md, Slash commands)."""

    def __init__(self, data_dir: Path):
        super().__init__(Path(data_dir) / "assistant" / "shortcuts.json", P.AssistantShortcut, 40)

    def put(self, name: str, text: str, by: str, taken: set[str], iid: str = "") -> P.AssistantShortcut | str:
        """Keep one, or change `iid`; else why not: "bad_name", "name_taken", "full", "gone"."""
        name, text = name.strip().lstrip("/／"), " ".join(text.split())
        with self.lock:
            items = self.all()
            if not text or not name or re.search(r"\s", name):
                return "bad_name"
            if name.casefold() in taken or any(x.name.casefold() == name.casefold() and x.id != iid for x in items):
                return "name_taken"
            if iid and all(x.id != iid for x in items):
                return "gone"
            if not iid and len(items) >= self.most:
                return "full"
            new = P.AssistantShortcut(id=iid or uuid.uuid4().hex[:8], name=name[:20], text=text[:500], by=by)
            self._save([new if x.id == iid else x for x in items] if iid else [*items, new])
            return new
