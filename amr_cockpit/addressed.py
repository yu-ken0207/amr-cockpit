"""Was that said to the robot? What a page that listens all the time hears (docs/assistant.md, Listening all the time).

Most of it is people talking to each other. Rules come first: nothing but a stop word stops the robot at once, and what
has neither the robot's name in it, nor was said soon after it was called, nor while a task runs, is nobody's business.
Only the rest is shown to a model, which says whether it was for the robot. Not sure: the page asks, and nothing is done
until somebody answers. What was not for the robot is let go of here: never logged, never kept.
"""
from __future__ import annotations

import difflib
import json
import re
import threading
import time
import unicodedata
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from . import protocol as P
from .assistant import YES
from .hearing import Ears
from .models import CLI, Model, ModelFailed, Models, chat

NAMES = {"zh-TW": "機器人", "en": "robot", "ja": "ロボット"}  # what it answers to unless Settings has another name
CALLED_S = 20.0  # after its name was called, sentences need no name for so long
JUDGE_S = 6.0  # a judgement later than this is of no use: the page asks instead
NO_SPEECH = 0.5  # a part that likely is no speech is only looked at for a stop
BYTES_S = 32000  # what a page sends: 16 kHz, 16 bit, one channel
OWN_LEAD_S, OWN_TAIL_S = 0.5, 3.0  # its loudspeaker starts some time after it is told to, and a room rings on
OWN_CHARS_S = {"wide": 3.5, "narrow": 11.0}  # how fast it speaks, on the slow side: Chinese and Japanese, others

# Nothing but a stop: whoever says it, whatever else is going on. Matched against the sentence without its spaces and marks.
# Speech recognition writes 停 as other words of nearly the same sound; those count when they stand alone.
_STOP = (r"(?:停止(?:動作|移動|前進|執行|任務|工作)?|暫停|停下(?:來|来)?|停住|停車|停|站住|煞車|剎車"
         r"|(?:不要|別|别|不准|不許)再?(?:動|动|走|往前|前進|靠近|過來)|[廷庭亭挺聽听](?:止|下來|下来|下)"
         r"|先結束|(?:結束|取消)(?:任務|工作)|(?:end|cancel)thetask"
         r"|stop(?:it|now|moving|there|rightthere|rightnow)?|halt|freeze|dontmove|donotmove|holdit"
         r"|止まれ|止まって|とまれ|とまって|止めて|停止して|ストップ|動くな|動かないで)")
_BEFORE = r"(?:欸|誒|诶|喂|嘿|嗨|哎|啊|快點|快|趕快|趕緊|立刻|馬上|請|先|你|給我|拜託|叫它|叫他|全部|hey|please|ok|okay|no|just|早く|すぐ)*"
_AFTER = r"(?:一下|下|了|啦|啊|吧|喔|哦|呀|它|他|please|now|ください|下さい|よ)*"
STOP = re.compile(rf"{_BEFORE}(?:{_STOP}{_AFTER})+")
STOP_ALONE = re.compile(r"[廷庭亭挺聽听]{1,3}")
# Nothing but "wait": stops what is running at once, and an assistant's task is not over with it.
WAIT = re.compile(rf"{_BEFORE}(?:(?:等一下|等一會|等等|等下|稍等|慢著|wait|holdon|hangon|待って|ちょっと待って){_AFTER})+")
CALL = re.compile(r"(?:欸|誒|诶|喂|嘿|嗨|哈囉|你好|啊|呀|喔|hey|hi|hello|ok|ねえ|おい)*")  # around the name when it is only called
# ...and before it when it is asked for something: 「可以請機器人去…嗎」
ASKED = re.compile(r"(?:欸|誒|诶|喂|嘿|嗨|哈囉|你好|啊|好|那|請|麻煩|拜託|可以|可不可以|能不能|hey|hi|hello|ok|okay|please|so|canthe|couldthe|ねえ|おい|じゃあ)*")
# A word of agreement says nothing about whom it is for; one that sets off ("開始", "go") is left to the model.
NODS = re.compile(r"(?:好|好的|好啊|好喔|好吧|嗯|喔|哦|對|對啊|是|是的|是啊|可以|可以了|行|沒錯|確定|ok|okay|yes|yeah|yep|sure|はい|うん|ええ)+")

JUDGE = """A robot drives around an office. A microphone there hears everything that is said, and speech recognition turned one \
utterance into text. Decide whether it was said TO the robot, or by people talking to each other or on the phone. \
Taking people's talk for an order makes the robot drive off for nothing: that is the worst mistake.

What this robot can do: drive to places, look and take photos, tell what it sees, speak, switch its lights, carry a shelf, patrol, \
follow or guide somebody, charge, answer questions about itself. It has no arms and cannot do people's work.

Answer JSON only: {"listener": who the speaker talks to, in a few words, "to": "order" | "about" | "people" | "unsure"}
- "order": told to the robot: something to do, find out or look at, a change of what it is doing, or an answer to what it asked. A request may \
sound like a question ("can you go and see...").
- "about": asks where the robot is, what it is doing, its battery, or whether it has done something, and wants only an answer ("has the \
robot been to the printer?"). Nobody asks it to go.
- "people": said to somebody else. The robot is only talked about (what happened to it, its price or project, slides and videos \
about it, a plan, an opinion, telling a colleague to tell it), another kind of robot is meant, or it is about people's own errands, files, \
meetings, meals, visitors. Also a question about any of these.
- "unsure": it could well be either.

Hints:
- The name at the start or end, as one calls somebody, then a request: to the robot. The name as the thing talked about: people.
- Without the name it is the robot's only if it fits what this robot can do and what is going on now. "I" or "we" going somewhere is people.
- While a task runs, a few words that cancel, change or add to its steps or places ("no need for the meeting room") are to the robot.
- Recognition mishears: a word may be written as another of the same sound, also the robot's name and the places."""


@dataclass
class Situation:
    """What the robot is about when something is heard."""
    name: str = NAMES["en"]
    called_s: float | None = None  # its name was called so many seconds ago; None: longer than CALLED_S, or never
    live: P.AssistantLive | None = None  # the assistant's task, if any
    places: list[str] = field(default_factory=list)
    own: str = ""  # what its loudspeaker was saying meanwhile

    @property
    def running(self) -> bool:
        return self.live is not None and self.live.state == "running"

    @property
    def waits(self) -> bool:
        """It waits for a person: for Start, or for an answer."""
        return self.live is not None and (self.live.state == "proposed" or self.running and (self.live.phase == "asking" or bool(self.live.change)))


def bare(text: str) -> str:
    """Without spaces, marks and capitals, full-width letters as ordinary ones."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum() or c == "ー")


def find_name(text: str, name: str) -> tuple[int, int, bool] | None:
    """Where the name is in `text` (both bare), and whether it is just that and not only like it: recognition gets one
    character of three wrong now and then (雞器人)."""
    name = bare(name)
    if not name:
        return None
    if (i := text.find(name)) >= 0:
        return i, i + len(name), True
    if len(name) < 3:
        return None
    n = len(name)
    best = max(((sum(a == b for a, b in zip(text[i:i + n], name, strict=True)), -i) for i in range(len(text) - n + 1)), default=(0, 0))
    return (-best[1], -best[1] + n, False) if best[0] >= max(2, round(n * 0.66)) else None


def is_stop(text: str, name: str = "") -> bool:
    """Nothing but a stop, with the robot's name or without."""
    said = bare(text)
    at = find_name(said, name)
    for t in {said, said[:at[0]] + said[at[1]:] if at else said}:
        if STOP.fullmatch(t) or STOP_ALONE.fullmatch(t):
            return True
    return False


def is_wait(text: str, name: str = "") -> bool:
    """Nothing but "wait", with the robot's name or without."""
    said = bare(text)
    at = find_name(said, name)
    return any(WAIT.fullmatch(t) for t in {said, said[:at[0]] + said[at[1]:] if at else said})


def is_own(text: str, own: str) -> bool:
    """Most of what was heard is what the loudspeaker was saying, give or take what recognition makes of it."""
    a, b = bare(text), bare(own)
    if not a or not b:
        return False
    same = sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks() if m.size > 1 or len(a) == 1)
    return same >= 0.5 * len(a)


def without_call(text: str, name: str) -> str:
    """The sentence without the name it begins with: "機器人，開始" is "開始" to the assistant."""
    m = re.match(rf"\W*{re.escape(name)}(?P<rest>.*)", text, re.I | re.S)
    rest = m["rest"].lstrip(" ,，、。.!！:：") if m else ""
    return text if not rest or rest[0] in "的'’のがは" else rest


def by_rule(text: str, now: Situation) -> str | None:
    """What needs no model: "stop", "wait", "called", "nothing", "order" or "ask"; None: the model is to say."""
    said = bare(text)
    if is_stop(text, now.name):
        return "stop"  # its own voice too: better one stop too many
    if not said or (now.own and is_own(text, now.own)):
        return "nothing"
    if is_wait(text, now.name):
        return "wait"
    at = find_name(said, now.name)
    if at is None:
        if now.called_s is None and not now.running:
            return "nothing"
        if NODS.fullmatch(said):
            return "ask" if now.waits else "nothing"
    elif at[2]:
        rest = said[:at[0]] + said[at[1]:]
        if CALL.fullmatch(rest):
            return "called"
        if now.waits and YES.fullmatch(rest):
            return "order"
    return None


def described(text: str, now: Situation) -> str:
    """What the model is shown."""
    at = find_name(bare(text), now.name)
    named = ("It is in the sentence." if at and at[2] else "Something that sounds like it is in the sentence." if at
             else "It is not in the sentence" + (f", but somebody called the robot {now.called_s:.0f} s ago." if now.called_s is not None else "."))
    doing = "nothing, it waits for orders"
    live = now.live
    if live is not None and live.state in ("running", "proposed"):
        steps = "; ".join(" ".join(x for x in (s.do, s.name, s.question or s.text or "") if x) for s in live.steps[live.at:])
        doing = f'{"a task" if now.running else "a plan is on the page, waiting to be started"}: "{live.goal}". Still to do: {steps or "nothing"}.'
        if live.question is not None:
            doing += f' It has just asked: "{live.question.text}" ({" / ".join(live.question.options)}).'
        elif live.change and now.running:
            doing += " It waits for somebody to say it may go on."
    return "\n".join([f"The robot's name: {now.name}. {named}", f"The robot is doing: {doing}", f"Places it knows: {', '.join(now.places) or 'none'}",
                      f"The utterance: {text}"])


def talked_of(text: str, name: str) -> bool:
    """The name stands inside the sentence, not where one calls somebody: 「叫機器人去印表機就好了」."""
    said = bare(text)
    at = find_name(said, name)
    return at is not None and at[2] and not ASKED.fullmatch(said[:at[0]]) and not CALL.fullmatch(said[at[1]:])


def ask_model(m: Model, text: str, now: Situation, timeout: float = JUDGE_S) -> str:
    """"order", "about", "people" or "unsure"; unsure too when the model fails or says something else."""
    try:
        got = json.loads(chat(m, JUDGE, described(text, now), timeout=timeout)).get("to")
    except (ModelFailed, ValueError, AttributeError):
        return "unsure"
    if got == "order" and talked_of(text, now.name):
        return "unsure"
    return got if got in ("order", "about", "people") else "unsure"


class Overhearing:
    """What the listening pages hear, judged. It keeps when each page's robot was last called and what the loudspeaker said
    in the last minute, and nothing that people said."""

    def __init__(self, models: Models, live: Callable[[], P.AssistantLive | None], places: Callable[[], list[str]]):
        self.models, self.live, self.places = models, live, places
        self._called: dict[str, float] = {}  # page -> when (time.monotonic())
        self._own: deque[tuple[float, float, str]] = deque(maxlen=20)  # from, to, what
        self._lock = threading.Lock()

    def name(self, lang: str) -> str:
        return self.models.limits().call_name.strip() or NAMES.get(lang, NAMES["en"])

    def speaking(self, speak: Callable) -> Callable:
        """`speak` of the robot, with what it says noted."""
        def told(text: str):
            now = time.monotonic()
            wide = sum(ord(c) > 0x2e80 for c in text)
            takes = wide / OWN_CHARS_S["wide"] + (len(text) - wide) / OWN_CHARS_S["narrow"]
            with self._lock:
                # one said while another is still being said comes after it
                starts = max([now, *(end - OWN_TAIL_S for _, end, _ in self._own)])
                self._own.append((now - OWN_LEAD_S, starts + takes + OWN_TAIL_S, text))
            return speak(text)
        return told

    def own_voice(self, began: float, ended: float) -> str:
        with self._lock:
            return " ".join(text for a, b, text in self._own if a < ended and began < b)

    def gone(self, page: str) -> None:
        self._called.pop(page, None)

    def hear(self, ears: Ears, page: str, audio: bytes, lang: str, came: float) -> P.AssistantOverheard:
        """An utterance as a page sent it, that came in at `came` (time.monotonic()); none: get ready for the first."""
        self.models.listening()
        if not audio:
            ears.warm()
            return P.AssistantOverheard(outcome="nothing", name=self.name(lang))
        name = self.name(lang)
        parts = ears.overhear(audio, lang, name)
        text = " ".join(t for t, silent in parts if silent <= NO_SPEECH or is_stop(t, name))
        return self.judge(page, text, lang, came - len(audio) / BYTES_S, came)

    def judge(self, page: str, text: str, lang: str, began: float, ended: float) -> P.AssistantOverheard:
        """What page `page` heard from `began` to `ended` (time.monotonic())."""
        called = self._called.get(page)
        now = Situation(name=self.name(lang), live=self.live(), places=self.places(), own=self.own_voice(began, ended),
                        called_s=began - called if called is not None and began - called <= CALLED_S else None)
        got = by_rule(text, now)
        if got == "called":
            self._called[page] = ended
        if got in ("stop", "called", "nothing"):
            return P.AssistantOverheard(outcome=got)
        if got == "wait":  # commands.wait_said does it, and knows whether anything runs
            return P.AssistantOverheard(outcome="stop", text=without_call(text, now.name)[:500])
        if got is None:
            m = self.models.job("listen")
            got = "unsure" if m is None or m.url == CLI else ask_model(m, text, now)  # people's talk goes to no cloud
        if got == "people":
            return P.AssistantOverheard(outcome="nothing")
        at = find_name(bare(text), now.name)
        if at and got != "unsure":
            self._called[page] = ended
        said = without_call(text, now.name) if got == "order" else text
        return P.AssistantOverheard(outcome="ask" if got in ("ask", "unsure") or now.own else "said", text=said[:500], about=got == "about")
