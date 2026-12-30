"""What the cameras show, judged by a model set in Settings › Models (docs/asks.md): the sentry's and the guard's questions, a
patrol's checks, finding things, and the photos of a patrol (patrol_judge.py).

One picture and one question at a time, so a small model that takes images does (gemma4:12b on a 12 GB graphics card). With none
set, the questions go to agents as before (asks.py). When the model stops answering, `ready` turns false until it answers again:
the modes then go on as without an agent, and the sentry says so.
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import replace
from typing import Callable

from . import protocol as P
from .models import Model, Models, chat

DOWN_AFTER = 3  # asked in vain this many times running, the model is taken to be out of reach...
RETRY_S = 30.0  # ...and tried again this often
ANSWER_TOKENS = 800  # an answer is a few words: a model going round in circles is cut off here
LANGUAGES = {"en": "English", "zh-TW": "Traditional Chinese (Taiwan)", "ja": "Japanese"}

SYSTEM = "You look at photos from the cameras of a small robot, close to the floor, and answer with JSON only."
YES_NO = ('This photo is from a robot\'s camera about 8 cm above the floor. Question: {question}\n'
          'Answer JSON only: {{"answer": "yes", "no" or "unsure", "confidence": a number from 0 to 1, "note": "one sentence in {language} on what '
          'you see"}}. When the photo is not clear enough to tell, answer "unsure".')
MORE_SMOKE = (
    "Two photos from a robot's camera, taken from about the same place. The first is from before: somebody went to look, and what looks like "
    "flames or smoke in it is none (a light on a machine, say). The second is from now. "
    'First name in "seen" what is bright or hazy in the second and whether it was there in the first. Then answer: are there smoke or flames in '
    "the second photo that are not in the first, or has the light grown, spread or begun to smoke? Answer JSON only: "
    '{{"seen": "...", "answer": "yes", "no" or "unsure", "note": "one sentence in {language}"}}. If you cannot tell, answer "unsure".')


def parsed(text: str) -> dict | None:
    """The JSON object in a model's answer, whatever it wrote round it."""
    a, b = text.find("{"), text.rfind("}")
    try:
        doc = json.loads(text[a:b + 1]) if 0 <= a < b else None
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


class Judge:
    """`models()`: they are made after the modes that ask. `lang()`: the language of the notes."""

    def __init__(self, models: Callable[[], Models], lang: Callable[[], str] = lambda: "en"):
        self.models, self.lang = models, lang
        self.lock = threading.Lock()
        self.vain = 0  # asked in vain, running
        self.down_since: float | None = None
        self._stop = threading.Event()

    @property
    def model(self) -> Model | None:
        return self.models().job("judge")

    @property
    def set(self) -> bool:
        return self.model is not None

    @property
    def ready(self) -> bool:
        return self.set and self.down_since is None

    def close(self) -> None:
        self._stop.set()

    def language(self) -> str:
        return LANGUAGES.get(self.lang(), "English")

    def look(self, prompt: str, images: list[bytes], timeout: float) -> dict | None:
        """The model's answer to `prompt` about `images`; None when it did not answer (not asked while out of reach), or not in JSON."""
        m = self.model
        if m is None or self.down_since is not None:
            return None
        try:
            quick = {"reasoning_effort": "none"} if ":11434" in m.url else {}  # Ollama: no thinking first, which took twice as long
            text = chat(replace(m, extra={"max_tokens": ANSWER_TOKENS, **quick, **m.extra}), SYSTEM, prompt, images, timeout)
        except Exception as e:  # noqa: BLE001  whatever went wrong on the way: no answer
            self._in_vain(str(e) or type(e).__name__)
            return None
        with self.lock:
            self.vain = 0
        return parsed(text)

    def yes_no(self, question: str, jpg: bytes, timeout: float) -> P.AskAnswer | None:
        return self._answer(self.look(YES_NO.format(question=question, language=self.language()), [jpg], timeout))

    def more_smoke(self, before: bytes, now: bytes, timeout: float) -> P.AskAnswer | None:
        """Whether there is smoke or fire in `now` that is not in `before`, a photo from there of what looks like it and is none."""
        return self._answer(self.look(MORE_SMOKE.format(language=self.language()), [before, now], timeout))

    def _answer(self, doc: dict | None) -> P.AskAnswer | None:
        if doc is None or doc.get("answer") not in ("yes", "no", "unsure"):
            return None
        c = doc.get("confidence")
        m = self.model
        return P.AskAnswer(answer=doc["answer"], confidence=c if isinstance(c, (int, float)) and 0 <= c <= 1 else None,
                           note=str(doc.get("note") or "")[:200], by=(m.model if m else "")[:40] or "model")

    # ---------- out of reach ----------
    def _in_vain(self, why: str) -> None:
        with self.lock:
            self.vain += 1
            if self.vain < DOWN_AFTER or self.down_since is not None:
                return
            self.down_since = time.time()
        print(f"{time.strftime('%H:%M:%S')} the model that looks at the photos does not answer: {why}", flush=True)
        threading.Thread(target=self._try_again, daemon=True, name="judge-retry").start()

    def _try_again(self) -> None:
        while not self._stop.wait(RETRY_S):
            m = self.model
            if m is not None:
                try:
                    chat(m, "Answer with JSON only.", 'Answer {"ok": true}', None, RETRY_S)
                except Exception:  # noqa: BLE001  not yet
                    continue
            with self.lock:
                self.vain, self.down_since = 0, None
            print(f"{time.strftime('%H:%M:%S')} the model that looks at the photos answers again", flush=True)
            return
