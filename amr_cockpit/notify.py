"""Sending messages out: to Discord, Slack, Telegram, LINE, or any program that takes a webhook.

A message is one dict, whatever it goes to: `title`, and optionally `description`, `color` and `url`, with a photo beside it; `data` is for a program only: what the sentence says, apart. Each channel puts it its own way.

Every channel has a queue and a thread of its own, so a slow or failing one never holds up a patrol or another
channel. When the network is down messages wait, in order, and go out once it is back (for up to MAX_AGE_S), each
saying when it was made if it is late: on 2026-11-14 the office Wi-Fi was down for two days. A channel whose server is
in trouble (HTTP 5xx) or has had too many is tried again likewise, the messages behind that one meanwhile.

What is needed to post (a webhook URL, a bot's token) is a secret: whoever has it can post there. It is kept in a file
only this user can read, never written to the log, and the page only gets its last characters back.
"""
from __future__ import annotations

import datetime
import html
import http.client
import json
import queue
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Callable, get_args

from . import __version__
from .files import write_text
from .protocol import ChannelInfo, ChannelKind, ChannelUpdate, TelegramChat

TIMEOUT_S = 10.0
TRIES = 3
RETRY_S = (10.0, 300.0)  # waiting for the network: first wait, and the longest (doubling in between)
PASSING_S = 60.0  # and the longest wait for a channel that is in trouble itself: the others in its queue go by
MAX_AGE_S = 3 * 86400.0  # a message still not sent after this long is dropped
LATE_S = 120.0  # sent this long after it was made, a message in plain text says when that was
KINDS: tuple[str, ...] = get_args(ChannelKind)

SECRET = {  # what each channel needs to post, as it is copied from there
    "discord": re.compile(r"https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+"),
    "slack": re.compile(r"https://hooks\.slack(?:-gov)?\.com/services/[\w/-]+"),
    "telegram": re.compile(r"\d{6,}:[\w-]{30,}"),
    "line": re.compile(r"[A-Za-z0-9+/=._-]{40,}"),
    "webhook": re.compile(r"https?://[^\s/]+\S*"),
}
TARGET = {  # who it goes to, where that is not part of the secret
    "telegram": re.compile(r"-?\d+|@\w+"),
    "line": re.compile(r"(?:[UCR][0-9a-f]{32})?"),  # empty: everyone who added the account as a friend
}


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


class ChannelError(ValueError):
    """What was entered for a channel cannot be used; the text is a code the page has words for."""


class ChannelStore:
    """The channels set up here: data/patrol/channels.json, readable by this user only."""

    def __init__(self, data_dir: Path):
        self.path = data_dir / "patrol" / "channels.json"
        self.lock = threading.Lock()
        self._bring_over(data_dir / "patrol")

    def _bring_over(self, folder: Path) -> None:
        """Up to 0.1 there was Discord only: its URL in a file of its own, the mention among the patrol settings."""
        old = folder / "discord_webhook"
        if self.path.exists() or not old.exists():
            return
        try:
            mention = json.loads((folder / "settings.json").read_text(encoding="utf-8"))["discord"]["mention"]
        except (OSError, ValueError, KeyError, TypeError):
            mention = ""
        url = old.read_text(encoding="utf-8").strip()
        if url:
            self._write({"discord": {"on": True, "secret": url, "mention": mention, "target": ""}})
        old.unlink()

    def _write(self, doc: dict) -> None:
        write_text(self.path, json.dumps(doc, ensure_ascii=False, indent=1), private=True)

    def all(self) -> dict[str, dict]:
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {k: c for k, c in doc.items() if k in KINDS and isinstance(c, dict) and c.get("secret")}

    def get(self, kind: str) -> dict | None:
        return self.all().get(kind)

    def info(self) -> list[ChannelInfo]:
        """Every kind of channel there is, set up or not, as the page shows them."""
        have = self.all()
        return [ChannelInfo(kind=k, ready=k in have, on=bool(c.get("on", True)), hint=c["secret"][-4:] if c else "",
                            mention=c.get("mention", ""), target=c.get("target", ""))
                for k in KINDS for c in [have.get(k, {})]]

    def put(self, kind: str, u: ChannelUpdate) -> None:
        with self.lock:
            doc = self.all()
            secret = u.secret.strip() if u.secret else doc.get(kind, {}).get("secret")
            if not secret or not SECRET[kind].fullmatch(secret):
                raise ChannelError("bad_secret")
            target = u.target.strip()
            if kind in TARGET and not TARGET[kind].fullmatch(target):
                raise ChannelError("bad_target")
            doc[kind] = {"on": u.on, "secret": secret, "mention": u.mention.strip(), "target": target}
            self._write(doc)

    def remove(self, kind: str) -> None:
        with self.lock:
            doc = self.all()
            if doc.pop(kind, None) is not None:
                self._write(doc)


class Channels:
    """Where messages go: every channel of `store` that is on."""

    def __init__(self, store: ChannelStore):
        self.store = store
        self.boxes: dict[str, Outbox] = {}
        self.lock = threading.Lock()

    def ready(self) -> bool:
        return any(c.get("on", True) for c in self.store.all().values())

    def post(self, mention: bool, message: dict, image: bytes | None = None) -> None:
        """Send later, in order; never blocks the caller. `mention`: somebody has to act, so it calls people
        (a mention where the channel has them; without it, channels that can do so deliver it silently)."""
        for kind, c in self.store.all().items():
            if c.get("on", True):
                with self.lock:
                    box = self.boxes.get(kind) or self.boxes.setdefault(kind, Outbox(kind, self._live(kind)))
                box.put(mention, message, image)

    def post_to(self, kind: str, mention: bool, message: dict, image: bytes | None = None) -> bool:
        """Send to one channel, also when it is off for other messages (an incident nobody took, incidents.py):
        whether it is set up."""
        if self.store.get(kind) is None:
            return False
        with self.lock:
            box = self.boxes.get(f"{kind}!") or self.boxes.setdefault(f"{kind}!", Outbox(kind, lambda: self.store.get(kind)))
        box.put(mention, message, image)
        return True

    def _live(self, kind: str) -> Callable[[], dict | None]:
        def config() -> dict | None:  # read for every message: it may have been changed, switched off or removed
            c = self.store.get(kind)
            return c if c is not None and c.get("on", True) else None
        return config

    def test(self, kind: str, text: str) -> tuple[bool, str]:
        """Send right away (the settings page's test button): whether it went, and why not."""
        c = self.store.get(kind)
        return SEND[kind](c, False, {"title": text}, None, time.time()) if c is not None else (False, "not set up")


class Outbox:
    """One channel's messages, sent one after another by a thread of their own."""

    def __init__(self, kind: str, config: Callable[[], dict | None]):
        self.kind, self.config = kind, config
        self.queue: queue.Queue = queue.Queue(maxsize=100)
        threading.Thread(target=self._loop, daemon=True, name=f"notify-{kind}").start()

    def put(self, mention: bool, message: dict, image: bytes | None) -> None:
        try:
            self.queue.put_nowait((mention, message, image, time.time()))
        except queue.Full:
            _log(f"{self.kind}: too many messages waiting, one dropped")

    def _loop(self) -> None:
        wait = RETRY_S[0]
        while True:
            mention, message, image, made = self.queue.get()
            while (c := self.config()) is not None:
                try:
                    ok, detail = SEND[self.kind](c, mention, message, image, made)
                except Exception as e:  # noqa: BLE001  one message that cannot be put together must not end the thread
                    ok, detail = False, type(e).__name__
                away, busy = detail.startswith("network"), _passing(detail)
                if ok or not (away or busy):
                    if not ok:
                        _log(f"{self.kind}: message not sent ({detail})")
                    wait = RETRY_S[0]
                    break
                if time.time() - made > MAX_AGE_S:
                    _log(f"{self.kind}: message dropped, not sent for too long ({detail})")
                    break
                wait = wait if away else min(wait, PASSING_S)
                _log(f"{self.kind}: {detail}; trying again in {wait:.0f} s")
                time.sleep(wait)
                wait = min(wait * 2, RETRY_S[1])
                if busy and not self.queue.empty():  # the trouble may be with this message: it goes behind the others
                    try:
                        self.queue.put_nowait((mention, message, image, made))
                    except queue.Full:
                        _log(f"{self.kind}: too many messages waiting, one dropped")
                    break


# ---------- one function a channel: (its settings, mention, message, photo, when it was made) -> (sent, why not) ----------

def _discord(c: dict, mention: bool, m: dict, image: bytes | None, made: float) -> tuple[bool, str]:
    at = datetime.datetime.fromtimestamp(made, datetime.timezone.utc).isoformat(timespec="seconds")
    embed = {**{k: v for k, v in m.items() if k != "data"}, "title": m["title"][:256], "timestamp": at}  # the most it takes
    if image is not None:
        embed["image"] = {"url": "attachment://photo.jpg"}
    payload = {"content": c["mention"][:2000] if mention else "", "embeds": [embed],
               "allowed_mentions": {"parse": ["everyone", "roles", "users"]}}
    if image is None:
        return _post(c["secret"], payload)
    return _post_form(c["secret"], {"payload_json": json.dumps(payload)}, "files[0]", image)


def _slack(c: dict, mention: bool, m: dict, image: bytes | None, made: float) -> tuple[bool, str]:
    """An incoming webhook takes no files: the photo is behind the link."""
    def esc(text: str) -> str:
        return html.escape(text, quote=False)  # &, < and > are the three Slack wants escaped
    card = {"fallback": esc(m["title"]), "title": esc(m["title"]), "text": esc(m.get("description", "")),
            "ts": int(made)}
    if "url" in m:
        card["title_link"] = m["url"]
    if "color" in m:
        card["color"] = f"#{m['color']:06x}"
    return _post(c["secret"], {"text": c["mention"] if mention else "", "attachments": [card]})


def _telegram(c: dict, mention: bool, m: dict, image: bytes | None, made: float) -> tuple[bool, str]:
    api = f"https://api.telegram.org/bot{c['secret']}/"
    base = {"chat_id": c["target"], "disable_notification": not mention}
    text = _text(m, made)
    if image is None:
        return _post(api + "sendMessage", {**base, "text": text[:4096]})
    fits = len(text) <= 1024  # the longest a photo's caption may be
    sent = _post_form(api + "sendPhoto", {**base, "disable_notification": str(not mention).lower(),
                                          "caption": text if fits else m["title"][:1024]}, "photo", image)
    return sent if fits or not sent[0] else _post(api + "sendMessage", {**base, "text": text[:4096]})


def _line(c: dict, mention: bool, m: dict, image: bytes | None, made: float) -> tuple[bool, str]:
    """LINE shows pictures only from a public https address, which the cockpit has not: the photo is behind the link."""
    body = {"messages": [{"type": "text", "text": _text(m, made)[:4900]}], "notificationDisabled": not mention}
    if c["target"]:
        body["to"] = c["target"]
    return _post(f"https://api.line.me/v2/bot/message/{'push' if c['target'] else 'broadcast'}", body,
                 {"Authorization": f"Bearer {c['secret']}"})


def _webhook(c: dict, mention: bool, m: dict, image: bytes | None, made: float) -> tuple[bool, str]:
    """Any program of yours (docs/notifications.md): the message as JSON, the photo as another part beside it."""
    body = {"title": m["title"], "text": m.get("description", ""), "mention": mention, "at": made,
            "fields": m.get("data", {}), "url": m.get("url", "")}
    if image is None:
        return _post(c["secret"], body)
    return _post_form(c["secret"], {"message": json.dumps(body, ensure_ascii=False)}, "photo", image)


SEND = {"discord": _discord, "slack": _slack, "telegram": _telegram, "line": _line, "webhook": _webhook}


def telegram_chats(token: str) -> list[TelegramChat]:
    """Who wrote to the bot lately, to pick where its messages go: nobody knows their own chat's number."""
    if not SECRET["telegram"].fullmatch(token):
        raise ChannelError("bad_secret")
    try:
        with _open(urllib.request.Request(f"https://api.telegram.org/bot{token}/getUpdates", headers=_headers())) as r:
            updates = json.loads(r.read())["result"]
    except urllib.error.HTTPError as e:
        raise ChannelError("bad_secret" if e.code in (401, 404) else f"HTTP {e.code}") from None
    except (OSError, http.client.HTTPException) as e:
        raise ChannelError(f"network: {type(e).__name__}") from None
    chats = {}
    for u in updates:
        for part in u.values():
            chat = part.get("chat") if isinstance(part, dict) else None
            if chat:
                name = chat.get("title") or " ".join(filter(None, (chat.get("first_name"), chat.get("last_name"))))
                chats[chat["id"]] = TelegramChat(id=str(chat["id"]), name=name or str(chat["id"]))
    return list(chats.values())


# ---------- inside ----------

def _text(m: dict, made: float) -> str:
    """A message as plain text, for channels without cards."""
    lines = [m["title"], m.get("description", "")]
    if time.time() - made > LATE_S:
        lines.append(time.strftime("%m-%d %H:%M", time.localtime(made)))
    return "\n".join(line for line in (*lines, m.get("url", "")) if line)


def _headers() -> dict:
    return {"User-Agent": f"amr-cockpit/{__version__}"}


def _open(req: urllib.request.Request):
    return urllib.request.urlopen(req, timeout=TIMEOUT_S)


def _post(url: str, payload: dict, headers: dict | None = None) -> tuple[bool, str]:
    return _send(url, json.dumps(payload).encode(), "application/json", headers or {})


def _post_form(url: str, values: dict, file_field: str, jpg: bytes) -> tuple[bool, str]:
    boundary = uuid.uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in values.items()]
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="photo.jpg"\r\n'
                 f'Content-Type: image/jpeg\r\n\r\n'.encode() + jpg + f"\r\n--{boundary}--\r\n".encode())
    return _send(url, b"".join(parts), f"multipart/form-data; boundary={boundary}", {})


def _send(url: str, body: bytes, ctype: str, headers: dict) -> tuple[bool, str]:
    for attempt in range(TRIES):
        req = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Content-Type": ctype, **_headers(), **headers})
        try:
            with _open(req):
                return True, ""
        except urllib.error.HTTPError as e:
            said = e.read()
            if e.code == 429 and (wait := _retry_after(e, said)) is not None:
                if attempt < TRIES - 1:
                    time.sleep(min(wait, 60.0))
                    continue
                return False, "rate limited"
            return False, f"HTTP {e.code}{_why(said)}"
        except (OSError, http.client.HTTPException) as e:  # no route, name not resolved, refused, timed out, cut off
            return False, f"network: {type(e).__name__}"
    return False, "rate limited"


def _passing(detail: str) -> bool:
    """Why a message was not sent is the channel's trouble, which passes: its server, or too many messages."""
    return detail.startswith(("HTTP 5", "HTTP 408", "rate limited"))


def _retry_after(e: urllib.error.HTTPError, said: bytes) -> float | None:
    """How long a channel that had too many messages asks to wait (Slack in a header, Discord and Telegram in the
    answer). None: it does not say, which on LINE means the month's messages are used up."""
    doc = _json(said)
    asked = e.headers.get("Retry-After") or doc.get("retry_after") or (doc.get("parameters") or {}).get("retry_after")
    try:
        return float(asked)
    except (TypeError, ValueError):
        return None


def _why(said: bytes) -> str:
    """What a channel says is wrong, in its own words."""
    doc = _json(said)
    text = doc.get("description") or doc.get("message") or said.decode("utf-8", "replace")
    return f" ({text})" if isinstance(text, str) and re.fullmatch(r"[^<>\n]{1,120}", text) and text[0] != "{" else ""


def _json(said: bytes) -> dict:
    try:
        doc = json.loads(said)
    except ValueError:
        return {}
    return doc if isinstance(doc, dict) else {}
