"""The models the assistant asks (docs/assistant.md, Models): one for planning, one for decisions, one for looking,
one for telling whether what a listening page heard was said to the robot (addressed.py).

Each job has an OpenAI-compatible server and model ([assistant], [assistant.decide], [assistant.look], or Settings ›
Models, kept in the data folder and winning over the config), and may have a fallback model, tried when the first
fails or times out. Planning may instead be done by the Claude Code CLI on this machine (`planner = "claude"`): it is
run with no tools and only its text answer is taken. Models on the network are kept loaded while the cockpit runs.
"""
from __future__ import annotations

import base64
import json
import shutil
import subprocess
import threading
import time
import urllib.request
from http.client import HTTPException
from dataclasses import dataclass, field
from pathlib import Path

from . import protocol as P
from .files import write_text

ASK_S = 90.0  # a model that takes longer than this has failed
CLAUDE_S = 180.0  # the CLI starts slower
WARM_S = 240.0  # Ollama unloads a model idle for 5 minutes
JOBS = ("plan", "decide", "look", "listen", "judge")
WATCH = "watch"  # what the lookout asks beside a task (lookout.py): the looking model's too, but not counted in `asking`


@dataclass
class Model:
    url: str  # OpenAI-compatible, up to /v1
    model: str
    api_key: str = ""
    extra: dict = field(default_factory=dict)  # added to each request, e.g. {"reasoning_effort": "none"}
    fallback: str = ""  # another model on the same server, tried when this one fails


class ModelFailed(Exception):
    pass


CLI = "claude"  # as a job's url: the Claude Code CLI on this machine answers, with the model named (looking excepted)


def chat(m: Model, system: str, user: str, images: list[bytes] | None = None, timeout: float = ASK_S) -> str:
    """One answer in JSON from `m`, its fallback if it fails. Raises ModelFailed when both did."""
    if m.url == CLI:
        return claude(system, user, m.model)
    errors = []
    for name in filter(None, (m.model, m.fallback)):
        try:
            return _chat(m, name, system, user, images or [], timeout)
        except (OSError, HTTPException, ValueError, KeyError, IndexError, TypeError) as e:
            errors.append(f"{name}: {type(e).__name__}: {e}")
    raise ModelFailed("; ".join(errors) or "no model")


def _chat(m: Model, name: str, system: str, user: str, images: list[bytes], timeout: float) -> str:
    content: str | list = user
    if images:
        content = [{"type": "text", "text": user}] + [
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(j).decode()}}
            for j in images]
    body = {"model": name, "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
            "response_format": {"type": "json_object"}, "temperature": 0, **m.extra}
    req = urllib.request.Request(m.url.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {m.api_key}"} if m.api_key else {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310  the address is the operator's own
        text = json.loads(resp.read())["choices"][0]["message"]["content"]
    if not isinstance(text, str):
        raise ValueError("no text in the answer")
    return text


def claude(system: str, user: str, model: str = "", timeout: float = CLAUDE_S) -> str:
    """Planning by the Claude Code CLI signed in on this machine: no tools, no saved session, text only."""
    exe = shutil.which("claude")
    if exe is None:
        raise ModelFailed("the claude command is not installed here")
    cmd = [exe, "-p", "--output-format", "text", "--tools", "", "--no-session-persistence", "--strict-mcp-config",
           "--system-prompt", system + "\nAnswer with the JSON object only, no other text."]
    if model:
        cmd += ["--model", model]
    try:
        done = subprocess.run(cmd, input=user, capture_output=True, text=True, timeout=timeout, check=False)  # noqa: S603
    except subprocess.TimeoutExpired as e:
        raise ModelFailed("claude took too long") from e
    if done.returncode != 0:
        raise ModelFailed(f"claude: {done.stderr.strip()[:200] or done.returncode}")
    text = done.stdout.strip()
    a, b = text.find("{"), text.rfind("}")  # it may wrap the object in a code fence
    if a < 0 or b < a:
        raise ModelFailed(f"claude gave no JSON: {text[:200]}")
    return text[a:b + 1]


class Models:
    """The jobs as set now: the config's, with what Settings › Models saved over them."""

    def __init__(self, data_dir: Path, plan: Model | None, decide: dict | None = None, look: dict | None = None,
                 planner: str = "model", limits: dict | None = None, judge: dict | None = None):
        self.path = Path(data_dir) / "assistant" / "models.json"
        self.base = {"planner": planner, "plan": _dict(plan), "decide": decide or {}, "look": look or {},
                     "listen": {}, "judge": judge or {}, "limits": limits or {}}
        self.lock = threading.Lock()
        self.saved: dict = {}
        self.asking = 0  # questions out now
        if self.path.exists():
            try:
                self.saved = json.loads(self.path.read_text())
            except (OSError, ValueError):
                self.saved = {}
        self._warm_stop = threading.Event()
        self._listen_kept = -WARM_S  # when the listening model was last kept loaded (time.monotonic())

    # ---------- settings ----------
    def _raw(self) -> dict:
        with self.lock:
            s = {k: {**self.base.get(k, {}), **self.saved.get(k, {})} for k in JOBS}
            s["planner"] = self.saved.get("planner", self.base["planner"])
            s["limits"] = {**self.base["limits"], **self.saved.get("limits", {})}
        return s

    def settings(self) -> P.AssistantModels:
        """As Settings › Models shows them: keys are never sent back, only whether there is one."""
        s = self._raw()
        return P.AssistantModels(planner=s["planner"] if s["planner"] in ("model", "claude") else "model",
                                 claude_here=shutil.which("claude") is not None, limits=self.limits(),
                                 **{k: _job(s[k]) for k in JOBS})

    def limits(self) -> P.AssistantLimits:
        try:
            return P.AssistantLimits(**self._raw()["limits"])
        except ValueError:
            return P.AssistantLimits()

    def save(self, new: P.AssistantModels) -> P.AssistantModels:
        """Keep `new`; a key left empty keeps the one there was, unless the job no longer has a server."""
        old = self._raw()
        doc: dict = {"planner": new.planner, "limits": new.limits.model_dump()}
        for k in JOBS:
            j = getattr(new, k).model_dump(exclude={"key_set"})
            # Carry a kept key over only while its server stays the same: a key the page cannot read back must not
            # follow the URL to a server somebody else chose, which would hand them the key (docs/accounts.md).
            if not j["api_key"] and getattr(new, k).key_set and j["url"] and j["url"] == old[k].get("url"):
                j["api_key"] = old[k].get("api_key", "")
            doc[k] = j
        with self.lock:
            self.saved = doc
            write_text(self.path, json.dumps(doc, ensure_ascii=False, indent=1), private=True)  # the servers' keys are in it
        return self.settings()

    def job(self, name: str) -> Model | None:
        """The model for job `name` (the lookout's is looking's); decisions and looking left empty take planning's server, and its model for
        decisions; listening left empty takes planning's fallback, the smaller and quicker one. None when there is none
        (no planning model; looking, and judging what the sentry and patrols see, without a model of its own)."""
        name = "look" if name == WATCH else name
        s = self._raw()
        plan, j = s["plan"], s[name]
        if name in ("look", "judge") and not j.get("model"):
            return None
        url, model = j.get("url") or plan.get("url", ""), j.get("model") or name == "listen" and plan.get("fallback") or plan.get("model", "")
        if not url or not model:
            return None
        own_server = bool(j.get("url")) and j.get("url") != plan.get("url")
        return Model(url=url, model=model, api_key=j.get("api_key") or ("" if own_server else plan.get("api_key", "")),
                     extra=dict(j.get("extra") or plan.get("extra") or {}),
                     fallback=j.get("fallback") or ("" if j.get("model") or name == "listen" else plan.get("fallback", "")))

    @property
    def ready(self) -> bool:
        """Something can plan."""
        return (self._raw()["planner"] == "claude" and shutil.which("claude") is not None) or self.job("plan") is not None

    def can_look(self) -> bool:
        return self.job("look") is not None

    # ---------- asking ----------
    def ask(self, name: str, system: str, user: str, images: list[bytes] | None = None) -> str:
        if name == WATCH:
            return self._ask(name, system, user, images)
        with self.lock:
            self.asking += 1
        try:
            return self._ask(name, system, user, images)
        finally:
            with self.lock:
                self.asking -= 1

    def _ask(self, name: str, system: str, user: str, images: list[bytes] | None) -> str:
        if name == "plan" and self._raw()["planner"] == "claude":
            try:
                return claude(system, user)
            except ModelFailed:
                if (m := self.job("plan")) is None:
                    raise
                return chat(m, system, user)
        m = self.job(name)
        if m is None:
            raise ModelFailed(f"no model for {name}")
        return chat(m, system, user, images)

    # ---------- kept loaded ----------
    def start(self) -> None:
        threading.Thread(target=self._warm, daemon=True, name="models-warm").start()

    def close(self) -> None:
        self._warm_stop.set()

    def _warm(self) -> None:
        wait = 1.0
        while not self._warm_stop.wait(wait):
            wait = WARM_S
            seen = set()
            for name in ("plan", "decide", "look", "judge"):  # the listening one only while a page listens
                m = self.job(name)
                if m is None or (m.url, m.model) in seen or ":11434" not in m.url:
                    continue  # only Ollama unloads models by itself
                seen.add((m.url, m.model))
                _keep_loaded(m)

    def listening(self) -> None:
        """A page listens: keep that job's model loaded too."""
        m = self.job("listen")
        if m is not None and ":11434" in m.url and time.monotonic() - self._listen_kept > WARM_S:
            self._listen_kept = time.monotonic()
            threading.Thread(target=_keep_loaded, args=(m,), daemon=True, name="models-listen").start()


def _keep_loaded(m: Model) -> None:
    """Ollama's own API: load the model and keep it for 10 minutes, generating nothing."""
    base = m.url.rstrip("/").removesuffix("/v1")
    try:
        req = urllib.request.Request(base + "/api/generate", data=json.dumps({"model": m.model, "keep_alive": "10m"}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310
            resp.read()
    except (OSError, HTTPException, ValueError):  # not there, or an address that is none: asked again in a while
        pass


def _dict(m: Model | None) -> dict:
    return {} if m is None else {"url": m.url, "model": m.model, "api_key": m.api_key, "extra": m.extra,
                                 "fallback": m.fallback}


def _job(d: dict) -> P.AssistantModel:
    return P.AssistantModel(url=str(d.get("url", "")), model=str(d.get("model", "")), key_set=bool(d.get("api_key")),
                            extra=dict(d.get("extra") or {}), fallback=str(d.get("fallback", "")))
