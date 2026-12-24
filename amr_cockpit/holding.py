""""Wait" and "go on", said to a robot at work: told by rule and not by a model, so that it stands still at once and goes on only
when somebody says so (docs/assistant.md, Saying something while it runs)."""
from __future__ import annotations

import re
import unicodedata

BEFORE = r"(?:欸|誒|诶|喂|嘿|嗨|哎|啊|快點|快|趕快|趕緊|立刻|馬上|請|先|你|給我|拜託|叫它|叫他|全部|hey|please|ok|okay|no|just|早く|すぐ)*"
AFTER = r"(?:一下|下|了|啦|啊|吧|喔|哦|呀|它|他|please|now|ください|下さい|よ)*"
NAME = r"(?:機器人|robot|ロボット)?"
WAIT = re.compile(rf"{NAME}{BEFORE}(?:(?:等一下|等一會|等等|等下|稍等|慢著|wait|holdon|hangon|待って|ちょっと待って){AFTER})+{NAME}")
GO_ON = re.compile(rf"{NAME}{BEFORE}(?:好了?|可以)?(?:你可以)?(?:(?:繼續|继续)(?:做|走|執行|前進|任務|工作)?|好了|可以了|可以走了|走吧|出發|開始"
                   rf"|(?:youcan)?(?:goon|goahead|continue|carryon|resume)|続けて|再開して){AFTER}{NAME}")

SAID = {
    "en": {"holds": "I have stopped. Say “go on” and I will.", "goes_on": "Going on."},
    "zh-TW": {"holds": "已停下，說「繼續」再接著做。", "goes_on": "繼續執行。"},
    "ja": {"holds": "止まりました。「続けて」と言うと再開します。", "goes_on": "再開します。"},
}


def bare(text: str) -> str:
    """Without spaces, marks and capitals, full-width letters as ordinary ones."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum() or c == "ー")


def is_wait(text: str) -> bool:
    return WAIT.fullmatch(bare(text)) is not None


def is_go_on(text: str) -> bool:
    return GO_ON.fullmatch(bare(text)) is not None
