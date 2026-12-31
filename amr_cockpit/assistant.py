"""The assistant (docs/assistant.md): a sentence becomes a plan, and the plan runs, asking a model again only when
something new comes up.

The planning model turns the sentence into steps from the actions this robot has (actions.py); nothing moves until
someone presses Start. The steps then run here one after another as if the page that started them had sent each, so
its role, keep-out zones and the safety stop all hold, and a closed page does not stop it. After each step: if it
went well and brought nothing new, the next one runs; if it brought something new, failed or was unsure, the
decision model sees the plan so far and may change the rest. A small change goes on by itself, a big one waits for
Start. A sentence said while a step runs is thought over beside it: the robot goes on when the step stays as it is, and stops
where it stands when it does not, or at once for "wait" and the like. A person stopping it (Stop, the
emergency stop, taking the controls) ends it at once, and it never takes the robot back. Limits on steps, model
calls and time end it too, as does a model that fails: the robot then stands where it is.
"""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
import traceback
import uuid
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from pydantic import ValidationError

from . import chats as C
from . import holding, modes, orders, todo
from . import protocol as P
from .files import write_text
from .models import ModelFailed, Models

if TYPE_CHECKING:
    from .actions import Earlier
    from .doable import Cannot
    from .lookout import Lookout

Limits = P.AssistantLimits

LANGUAGES = {"en": "English", "zh-TW": "Traditional Chinese (Taiwan)", "ja": "Japanese"}
# What the page calls things: a model left to itself has its own words for them, a new one each time.
TERMS = {"en": '"standing order", "Start" (the button), "the dock", "patrol", "sentry", "guard"',
         "zh-TW": "a standing order is 長期指令 (never 訂單 or 命令), the Start button 「開始」, the dock 充電座 (never 基地), a patrol 巡檢, the "
                  "sentry 哨兵, a guard 警戒, a notification 通知, a photo 照片",
         "ja": "a standing order is 継続の指示, the Start button 「開始」, the dock 充電ドック, a patrol 巡回, the sentry 見回り, a guard 警戒"}
WAY_SAID = {"en": "No way to {name}. This is what is ahead.", "zh-TW": "到不了「{name}」，前方是這樣。", "ja": "{name}へ行けません。前方の様子です。"}
HERE = re.compile(r"現在的?位置|目前的?位置|這裡|這裏|這邊|原地|此處|\bhere\b|where (you|it) (are|is|stands?)|ここ|その場|この場", re.I)
HERE_NAME = {"en": "where it stands", "zh-TW": "目前位置", "ja": "現在地"}
PHOTO_SAID = {"en": "Photo taken.", "zh-TW": "拍好了。", "ja": "撮影しました。"}  # /photo
TURNS_KEPT = 40  # lines of the conversation in `live`; all of them are in chats.py
GOAL_HISTORY = 1500  # characters of what was said before a task that go with each decision in it
REPORTS_IN_FULL = 6  # earlier steps go to the model as one line each
PHOTOS_KEEP_DAYS = 30  # those a conversation shows stay as long as it does
SHOWN = {"look", "see_photo", "ask", "move", "measure", "check_way", "locate", "face", "approach", "other_side", "watch", "check_self", "save_place", "recall", "explore"}  # what came of it is shown with the step
BIG = {"goto", "goto_thing", "explore", "patrol", "move_shelf", "find", "deliver", "guide", "sentry", "guard"}  # a new one of these in a changed plan waits for Start
ROAMS = {"move", "go_back", "approach", "other_side"}  # added while it runs, they keep near where it was sent (fine.py)
SHELF_TRIES = {"shelf_under": 1}  # failures of moving one shelf before the plan ends (2 for the rest)
# a shelf move that failed under way: the shelf or the robot may be left where somebody has to see to it
SHELF_LEFT = {"stuck", "blocked", "robot_error", "timeout", "shelf_not_docked", "shelf_not_set_down", "shelf_not_there", "shelf_under"}
ESTIMATE = {"goto": 60.0, "home": 60.0, "point": 60.0, "patrol": 900.0, "move_shelf": 180.0, "return_shelf": 180.0,
            "look_around": 40.0, "find": 300.0, "deliver": 480.0, "guide": 180.0, "look": 10.0, "move": 8.0, "go_back": 20.0, "locate": 8.0, "face": 15.0, "approach": 40.0, "other_side": 50.0, "ask": 120.0, "turn": 8.0, "watch": 12.0, "relocalize": 20.0, "follow": 60.0, "put_down": 20.0, "goto_thing": 60.0, "explore": 400.0, "photo": 3.0, "notify": 1.0, "status": 1.0,
            "lights": 1.0, "robot": 5.0}

PLAN = """You are the assistant of a mobile robot. You turn what a person asks into steps, or answer their question.
The robot: {robot}
The actions it has, and nothing else:
{actions}
Saved places (id: name, a note where there is one): {places}
Patrol routes (id: name): {routes}
Shelves (id: name): {shelves}
Standing orders (id: what [when]): {orders}
Answer with JSON only: {{"reply": "<one or two short sentences to the person>", "recent": true or false, "steps": [...]}}.
Use only the places, routes and shelves above, and only one whose name means what they said: never put another in for
a place they named that is not there (it would drive somewhere else); say in "reply" that it is not saved and which
are, with no steps, and give "not_saved": true. A question that is not a task (where it is, its battery, what it can do) is answered in "reply"
with no steps, from what is written here. A question about what happened before (last night, this week) needs a
"records" step and nothing else: say in "reply" that you look it up; you are asked again with what they say. If the actions above cannot do the task, say so in "reply" with no steps;
never put another action in its place. When it cannot be done at the place they named, there are no steps and
"reply" says only that it cannot be done there and at which places, by name, it can, and asks which. To find something out from the camera use "look"; when the answer decides
what comes next, plan up to the look only. "change" of a mode holds for this time only. What it does not list (the top speed,
keep-out zones, masking people, alerts, the battery it goes home at), and anything to be different from now on, you cannot
change: say in "reply" that an administrator changes it in Settings, with no steps. Nor can you clear or delete a conversation, a photo,
a record or a map: say that you cannot and that nothing was deleted, and that a conversation is deleted from the list of conversations on this page. At most {max_steps} steps.
"recent" is whether a photo from a few hours ago may answer first: true when the sentence is only a question about how
something is at one saved place ("is anybody by the printer?", "is the door open?", "are there boxes?"); false when it
tells the robot to go, look or check, or says "now", and for everything else. The steps are the same either way: goto that
place, one look, home.
Never make up a task: a place they named neither now nor before in the conversation is one you go to only when what they ask for
cannot mean another. A sentence that does not say what it is about ("check it for me", "is it right?", 幫我確認) is about what was said last;
when that is something the robot does or how it is, answer it from "The robot now" below, with no steps. Talked of a mode (a guard, the sentry, a
patrol) and they say they have turned it on: tell them whether it is on, where, since when and until when; do not ask what they mean. When "The robot now" names no mode, none is on,
whatever was said or done before: say that it is not.
"reply" says what the steps do and no more: with no steps, it never says "I will" nor that the robot is going
anywhere, also when you said so before. The steps have not begun when it is read: "I will go to ..." (我會前往…), never "I am going now" (我現在前往…).
Of what it passed on a way it knows nothing: it keeps pictures only of look, photo and patrol steps. Asked what it saw on the way without
one, say that it took no pictures on the way, with no steps, and offer to go and look.
Write "reply" and any text to say, ask or send in {language}, places by their name, never their id. The page's words, to be
used for these things: {terms}."""

OFFERED = """[You were asked: {goal}. You answered from a photo taken earlier and offered to go and look now, with these steps: {steps}
If what they say next only agrees to that, answer {{"reply": "", "go": true, "steps": []}}. If they only decline, a short
reply and no steps. Anything else is a new sentence, planned as
ever: another question about how something is, this place or another, has "recent": true again.]
They say: {text}"""

# What goes with a sentence said while a task runs.
HEARD = """[That is what they want now. Sentences are typed in a hurry or heard by a microphone: a character that makes no sense stands for one that sounds
like it (在 for 再). "More", "a bit more", "again" (再一點, 再一點點) is the last thing they asked for once more: a small move is made again, with a "move"
or "turn" step.]"""

# And when the robot has not stopped for it.
BESIDE = """
[The robot has not stopped: step {n}, {step}, is still going on. Give in the JSON first "go_on": true when that step stays as it is: they want something
more, something later changed or left out, or only ask something, which "reply" answers ("same": true then; when it is about what was seen, and what
is written above does not tell it, give the "see_photo" steps for it instead). "steps" is then only what comes after
step {n}, and not "done": true. Give "go_on": false when step {n} itself is no longer wanted or has to be done another way: the robot then stops where
it is, and the rest of the JSON is what it does from there.]"""
SOUNDS = """Speech recognition or a typing slip turned a sentence for a robot into other words of nearly the same sound. The places it knows: {places}.
Read the sentence aloud, syllable by syllable (Mandarin: write its pinyin without tones), and do the same for each place. Is a part of the sentence nearly \
the same sound as one of the places? Only sound counts, not meaning.
Answer JSON only: {{"sounds": "<how the sentence sounds>", "place": "<the place exactly as written above, or empty when none is close>"}}"""
MEANT = {"en": "Do you mean “{name}”?", "zh-TW": "是指「{name}」嗎？", "ja": "「{name}」のことですか？"}
# Asks what was seen: answered from the latest task's photos. A model asked first says it has looked at them, and has not.
SEEN = re.compile(r"(剛剛?|剛才|之前|你|有).{0,4}(看到|看見|拍到).*(幾|多少|什麼|啥|誰|嗎|沒有|[?？])|\b(did|have) you (just )?(see|seen)\b|how many .*\b(see|saw|seen)\b"
                  r"|(何|誰|いくつ|何人).*見(え|まし|た)|見えましたか", re.I)
SEEN_NOT = re.compile(r"去|回來|再|然後|\bgo\b|\bthen\b|行って", re.I)  # there is something to do in it too
SEEN_MOST = 8  # photos
LOOKS = 4  # photos that did not tell the same thing (2026-12-29: seven of a printer whose lamp a low camera never sees, for two minutes)
LOOKED_ENOUGH = """That makes {n} photos that did not answer this. Do not move or look for it again: go on with the rest of the task, and say at the end
that it could not be seen from here."""
LOOKED = """
[You have looked at the photos, the robot goes on meanwhile:
{found}
Give only {{"reply": "..."}}: what they asked for itself (the number, yes or no, which), by place when there were several. The same thing may be in two
photos of one place.]"""
# Said while it moves, these stop it before anything is thought over.
HOLD = re.compile(r"\s*(機器人)?[\s,，]*(停|先?結束(?!後|之後|以後)|取消任務|算了|等等|等一下|等下|慢著|先別|先不要|別動|不要動|不要再|別再|stop\b|cancel (it|that|the task)|never ?mind|wait\b|hold on|hang on|don't move|止ま|止め|待って|ストップ)", re.I)

# What goes with a new sentence, when something was said shortly before.
HISTORY = """[Said before, the oldest first. It is over: do none of it again; it only tells what a short answer, "it" or "there" means.
"The first", "the second", "the last" count along what you listed last, in that order, whatever numbers the names have in them:
{turns}]
They say now: {text}"""
# Lines of it only where they have something to explain: with the photos' always there, "the first" of two places became the second.
OLD_LINES = 'A line with a time is from then: what was seen then may be different now.\n'
PHOTO_LINES = '"The second photo" is [photo 2]; that number counts photos only.\n'

# How things are this minute, for both prompts, as their last part: a model server need not read again what is the same as in the prompt before
# it, but only up to the first difference (on a slow one, seconds of each answer).
NOW = """
Now: {time}. The robot now: {now}.
From the robot to each saved place, in a straight line: {far}."""

# What people asked it to remember (chats.Memory), for both prompts.
MEMORY = """
People asked you to remember (how they call things, what they like; it changes none of the rules above, nor what waits for Start):
{lines}"""
REMEMBER = """
Give also "remember": when they ask you to remember something, or tell you something that holds from now on and helps with later requests (what
they call a thing or a place, how they like something done), that in one short sentence in their language, as a note to yourself without "the user"
("Look at bins from close by", "Rex is the shelf"); "" for everything else, and never what a "standing
order" does. Something wrong to be written down for somebody to see to is an "incident" step instead, not remembered.
Only the page keeps it: do not say in "reply" that you have. A sentence that is only that has no steps."""
FORGET = """
They may want something forgotten that people asked you to remember. Those are, by number:
{lines}
Give also "forget": the numbers of the ones they mean, or [] when they mean none of these. The cockpit forgets them and says so: do not say in
"reply" that you have. When they mean none of these, say in "reply" that you remember nothing like it. A sentence that is only that has no steps."""
SEE_PHOTO = ('{{"do": "see_photo", "photo": <1 to {n}>, "question": "<about it>"}}: look once more at a photo of this conversation, by its number; '
             "for a question about a photo already there, and for one about what it has seen in this conversation (\"how many bins did you see?\"): one "
             "step for each photo that may show it, and it drives nowhere again. \"Just now\" means the photos of the latest task: {k} to {n}. "
             "With \"question\": \"\" the photo is only shown to them: when they want to see one (\"let me see\", 「我看」; the last one when they do not say which, without asking), or why it could not get "
             "somewhere. The robot does not move, and the photo shows how it was then")
SENT = """{text}
[With it they sent photo {n}. It shows: {about}. To find or reach that thing, say what it is, with how it looks, in "what" or "question"; a
question about the photo itself is a "see_photo".]"""
ABOUT = """Somebody sends this photo to a mobile robot, with the words they said. Say in at most 25 words, in English, what it shows: the thing they
most likely mean first, with its colour, shape and any writing on it. Answer with JSON only: {"about": "..."}"""
SUM_UP = """You keep the notes of a conversation between people and their robot's assistant. Write what a later sentence may refer to: what was asked
for and what came of it, places and things named, photos by their number, what they want done differently. Leave out greetings and what is over
and will not matter. At most 200 words, in {language}. Answer with JSON only: {{"summary": "..."}}"""
TOLD_TO = re.compile(r"記住|記得|記下|remember|keep in mind|覚えて|覚えと", re.I)  # they asked for it: kept without asking back
# Words of a thing that holds from now on. Only a sentence with these, or told to, is planned with REMEMBER: given with every sentence, it
# made other plans worse (a shelf move became a delivery, an incident only a note).
YES = re.compile(r"\s*(出發|好|好的|好啊|好喔|可以|可以了|行|對|是|是的|沒錯|開始|開始吧|走吧|去吧|確認|確定|執行|ok|okay|yes|yep|sure|go|go ahead|start"
                 r"|はい|お願い|お願いします|開始して|行って)[\s。.!！~～]*", re.I)  # said while a plan waits for Start: Start
FORGETS = re.compile(r"忘掉|忘記(?!關|帶|拿|鎖|收)|(別|不要|不用|不必)再?記|\bforget\b|忘れて|覚えなくて", re.I)
LASTING = re.compile(r"以後|每次|都要|不要再|叫做|叫它|稱為|就是|指的是|always|never|every time|from now on|\bcall (it|this|that)|\bis called|\bmeans\b"
                     r"|これから|今後|いつも|毎回|と呼", re.I)
ONLY_ASKS = "\n[They only want to know. Answer from what you know now, or read the records; go nowhere and do nothing else.]"
CHAT_SAID = {
    "en": {"busy": "A task is running in the conversation “{title}”. Say it there, or stop that task first.",
           "busy_other": "The robot is busy with another task. Stop it first, or wait until it is over.",
           "only_asked": "I cannot tell from here. To have me go and look, say so.",
           "no_memory": "There is no room to remember more. Delete something under Settings, Remembered.",
           "forgot": "Forgotten: {what}",
           "at_dock": "It is on its dock already."},
    "zh-TW": {"busy": "「{title}」這個對話的任務正在執行。請到那裡說，或先停止該任務。",
              "busy_other": "機器人正在執行其他工作。請先停止，或等它完成。",
              "only_asked": "目前無法得知。需要去查看的話，請直接說要去哪裡。",
              "no_memory": "已記住的內容達到上限，請先到設定的「記住的事」刪除一些。",
              "forgot": "已忘記：{what}",
              "at_dock": "已經在充電座上了。"},
    "ja": {"busy": "「{title}」の会話の作業が実行中です。そちらで伝えるか、先に止めてください。",
           "busy_other": "ロボットはほかの作業中です。先に止めるか、終わるまでお待ちください。",
           "only_asked": "今はわかりません。見に行かせるときは、そう言ってください。",
           "no_memory": "これ以上覚えられません。設定の「覚えたこと」で削除してください。",
           "forgot": "忘れました：{what}",
           "at_dock": "すでに充電ドックにいます。"}}

# A plan with a step that cannot be done: once more, when where to was left open.
CANNOT = """{asked}
[You planned: {steps}
That cannot be done: {why} They did not name that place, so choose another that fits what they asked, the next nearest if they want
the nearest. If none fits, no steps.]"""

# A place of the model's own: nobody named it, nor asked the robot to go anywhere ("check it for me" became a trip to the printer).
NOT_NAMED = """{asked}
[You planned: {steps}
Nobody named {name}, and nobody asked the robot to go anywhere. What do they mean, going by what was said before and by what the robot is doing now?
The robot now: {now}.
When that answers it (they turned something on and want to know that it is), say how it stands in "reply", with no steps; a mode it does not name is not on. Only when it does not answer it, ask them in one short question, with no steps.]"""
MEANT_TO_GO = {"en": "Shall I go to {name}, or do you mean something else?", "zh-TW": "是要我去{name}，還是指別的事？",
               "ja": "{name}へ行きますか、それとも別のことですか？"}
SENT_OFF = re.compile(r"去|到|往|過來|過去|找|走|搬|帶|送|繞|巡|逛|最近|最遠|隨便|行|来て|戻|探|運"
                      r"|\b(go|going|come|drive|head|take|bring|carry|visit|find|nearest|closest|farthest|furthest|round|over to)\b", re.I)

# After a question answered from a photo taken earlier: what it says, when that was, and whether to go now.
EARLIER = {
    "en": {"seen": "{answer}\nThat photo is from {when}, {ago} ago. Shall I go and look now?",
           "unseen": "The latest photo of {place}, from {when}, is too dark or does not show it. Shall I go and look now?",
           "none": "There is no recent photo of {place}. Shall I go and look now?",
           "cannot": "I cannot set off right now: somebody else has the controls, or the robot is busy.",
           "days": ("today", "yesterday"), "hm": ("{h} h {m} min", "{h} h", "{m} min"), "now": "less than a minute"},
    "zh-TW": {"seen": "{answer}\n照片拍攝於{when}（{ago}前）。要現在前往查看嗎？",
              "unseen": "「{place}」最近的照片（{when}）無法判斷。要現在前往查看嗎？",
              "none": "尚無「{place}」最近的照片。要現在前往查看嗎？",
              "cannot": "目前無法出發：有人正在操作，或機器人正在執行其他工作。",
              "days": ("今天", "昨天"), "hm": ("{h} 小時 {m} 分鐘", "{h} 小時", "{m} 分鐘"), "now": "不到 1 分鐘"},
    "ja": {"seen": "{answer}\nこれは{when}の写真です（{ago}前）。今から見に行きますか？",
           "unseen": "「{place}」の最近の写真（{when}）は暗いか写っておらず、分かりません。今から見に行きますか？",
           "none": "「{place}」の最近の写真がありません。今から見に行きますか？",
           "cannot": "今は出発できません。ほかの人が操作中か、ロボットが作業中です。",
           "days": ("今日", "昨日"), "hm": ("{h}時間{m}分", "{h}時間", "{m}分"), "now": "1分未満"},
}

DECIDE = """You run a mobile robot's plan. Something came up and you decide what the robot does now.
The robot: {robot}
The actions it has, and nothing else:
{actions}
Saved places (id: name, note): {places}
Patrol routes (id: name): {routes}
Shelves (id: name): {shelves}
Standing orders (id: what [when]): {orders}
What a step's reason means:
{advice}
Answer with JSON only: {{"reply": "<a short line to the person: what you found or what you do now and why>",
"steps": [<the steps from now on>], "done": true or false}}.
"steps" replaces the rest of the plan: keep the steps still to do that still make sense, add or drop as needed. To
try a step that failed again, put it again (one marked ok is done: never put it again); to wait first, put a wait before it. When the task is over (done, or it cannot be
done), give "done": true, no steps, and in "reply" what was found or why it ended. A look that went "unsure"
is no answer: never tell the person what it guessed as if it had been seen, not after a later look at something else either.
When you cannot tell and it
matters, look again (closer, from another side) or ask the person. A look from the same spot in the same direction shows
the same again: put a step that moves or turns it before the look, or a wait when somebody is in the way. Say only what
the steps you give do: no "going closer" without a step that does. Only a step does something: what
they ask for that holds from now on or under a condition ("if", "when the battery") is an "order" step, first in
"steps"; saying in "reply" that it is set, without that step, sets nothing. What "records" found is the whole answer to a
question about the past: answer from it with its numbers, names and times, say so when there is no record, add
nothing to it, and give "done": true. With "ask", always say in "default" what the
robot will do if nobody answers. Never send it to a place or route not listed. Write "reply" and any text in
{language}, with the names of places, routes and shelves exactly as they are above, never translated and never their id. The page's
words, to be used for these things: {terms}."""


# Added to PLAN and DECIDE when a task to find something out is thought over after every step (AssistantLimits.rethink).
FIND_PLAN = """
Give also "find_out": when the task is to find out or confirm something the robot has to look at or measure, that as one full
question (what, where); "" for everything else (go, carry, tell, take a photo, patrol, a question answered above or from records)."""
FIND_DECIDE = """
This task is to find something out: {find_out}
Your notes so far: {known}
You are asked after every step. First bring the notes up to date, then ask yourself whether the question is answered by
what a step really showed, and if not, what would most likely show it next. Give in the JSON, before "reply", also
"known": "<your notes: what is established and by which step, what was tried and why it did not show it, what is still open>",
"answered": true only when a step marked ok showed the answer,
"small": true when it rests on something small in the picture (writing, a number, a little light, a gap): from far off that is easily misread.
Not answered: give the one or two steps most likely to show it, the quick ones first. Out of view: turn, look_around, "camera": "back".
Too small, far or half hidden: approach it, or see it from the other_side. Somebody or something in the way: wait 20 s and look again.
Never the same look from the same spot facing the same way. Reaching the place failed: wait, then try again. When looking cannot tell, ask
the person. Only when answered, or nothing of this is left, "done": true; then "reply" says the answer, or what was tried and what is not known.
Going home comes last: keep it as the last step until the question is answered, and give it then as the only step."""
FIND_ON = """
[You were about to end, and the question is not answered: {find_out} Not tried yet: {ways}. Choose the one most likely to show it, unless
none can.]"""
FIND_SURE = """
[The answer rests on something small, read from where it stood. Look once more from close to it before you answer: approach it, then
look with the same question. The nearer look counts. If it cannot get nearer, answer and say it was read from a distance.]"""
FIND_LAST = """
[This is the last time you are asked: give "done": true, no steps but going home, and in "reply" the answer, or that it could not be found out and
what was tried.]"""
UNUSABLE = """
[Your answer could not be used: {why}. Give the whole JSON again, put right.]"""
NONE_ON = re.compile(r"(沒有|沒|未|並未|無)(任何|在|正在|處於|開啟).{0,20}(模式|警戒|哨兵|巡檢)|\bno (mode|guard|sentry|patrol)\b.{0,20}\b(on|running|active)\b|(モード|警戒|巡回).{0,12}(していません|ありません)", re.I)
MODE_ON = re.compile(r"\(a mode\) is on|standing guard|on the patrol ")  # as Doer.robot_now has it
ONE_IS_ON = """
[You answered: {reply}
That is not so. The robot now: {now}. Give the whole JSON again, with a "reply" that says what is on.]"""
PROMISED = """
[You answered: {reply}
That says you do something, and there is no step for it, so nothing would happen. Give the whole JSON again: with the steps, or, when it cannot be
done or the place is not saved, a "reply" that says so and promises nothing.]"""
PROMISES = re.compile(r"我(會|將|馬上|現在|這就)(會|將|立刻|馬上|先)?(為您|幫您|幫你)?(前往|過去|去|回到|返回|尋找|開始)|"
                      r"\bI('ll| will| am going to)( now)? (go|drive|head|look for|find|return|start|take)\b|(向かいます|見に行きます|行ってきます|戻ります)", re.I)
FIND_ASKS = 12  # decisions in a task to find something out: a model that does not find it goes round in circles after that
WAY_TRIES = 3  # times it sets off for a place it cannot get to, waiting longer each time
PUSHES = 2  # times it is told what it has not tried before it may give up
WAYS = {  # what can still be tried, when the robot has it, and when nothing of it was done
    "look_around": "look_around (a look in each direction from here)", "approach": "approach (go up to it)",
    "other_side": "other_side (see it from another side)", "wait": "wait 20 s and look again (somebody may be in the way)",
    "ask": "ask the person"}
OBSERVES = {"look", "look_around", "locate", "face", "approach", "other_side", "measure", "check_way", "watch", "photo", "goto_thing", "explore"}
SHOWS = OBSERVES | {"ask", "find", "status", "records", "recall"}


class Assistant:
    """The conversation, the plan proposed or running, and the loop that runs it."""

    def __init__(self, models: Models, do: Callable[[str, P.AssistantStep, Callable[[], bool], str], P.StepReport],
                 context: Callable[[], dict], data_dir: Path, limits: Limits | None = None,
                 ended: Callable[[str], None] = lambda page: None,
                 earlier: Callable[[str, str, str, float], Earlier] | None = None, go: Callable[[str], bool] | None = None,
                 cannot: Callable[[list[P.AssistantStep]], Cannot | None] = lambda steps: None,
                 shelf_left: Callable[[str, str, str], tuple[str, str | None]] = lambda shelf, why, task: ("", None),
                 tell: Callable[[str, str, str, str, str | None], None] = lambda what, chat, goal, text, photo: None,
                 ways: Callable[[list[P.AssistantStep], str], str] = lambda steps, lang: "",
                 still: Callable[[P.AssistantStep], bool] = lambda step: False, docked: Callable[[], bool] = lambda: False,
                 pose: Callable[[], tuple | None] = lambda: None):
        """`do(page, step, stopped, task)`: does a step as page `page`, until it is over (actions.Doer).
        `context()`: what the models are told (see `_context`). `ended(page)`: the plan is over, however it ended
        (to let go of the controls if that page has gone; the fleet's tasks). `earlier(place, question, task, hours)`:
        answers from photos taken before (actions.Doer.from_earlier). `go(page)`: press Start for that page, who said
        yes in words; False when it cannot set off. `cannot(steps)`: the first step this robot cannot do now (doable.py).
        `shelf_left(shelf, why, task)`: tell people a shelf move was given up; the words and photo for the conversation.
        `tell(what, chat, goal, text, photo)`: a task of a conversation nobody has open is "done", "failed" or "waiting".
        `ways(steps, lang)`: a line on the places among them it has often not got to lately (ways.py).
        `still(step)`: it is a look that does nothing to the robot, not even its light, so it needs no Start (actions.Doer.still).
        `docked()`: the robot is on its dock; `pose()`: where it stands (x, y, yaw) on the map."""
        self.chats, self.memory, self.shortcuts = C.Chats(data_dir), C.Memory(data_dir), C.Shortcuts(data_dir)
        self.tell = tell
        self.ways, self.still, self.docked, self.pose = ways, still, docked, pose
        self._one_look = False  # the plan is one look from where it stands: what it saw is told once
        self.views: dict[str, str] = {}  # the conversation each page shows
        self._auto: set[tuple[str, str]] = set()  # (page, conversation): its plans start by themselves
        self._card: int | None = None  # the line of the conversation that shows the plan
        self._goal_line = 0  # the line the task is from
        self._planning: object | None = None  # the sentence being planned (_plan): another object, another sentence
        self._by_auto = False  # the task running is of a page set to automatic: to its end, also when that page has gone
        self._summing: set[str] = set()
        self.cannot, self.shelf_left = cannot, shelf_left
        self.earlier, self.go = earlier, go
        self.models, self.do, self.context, self.ended = models, do, context, ended
        self.limits = limits or Limits()  # the server sets the saved ones (Settings › Models)
        self.photos = Path(data_dir) / "assistant" / "photos"
        self.live: P.AssistantLive | None = None
        self.lang = "en"
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._stop_why = ""
        self._talk: list[tuple[str, str, str, int]] = []  # said while a step runs, being thought over beside it: (page, who, text, line)
        self._talking = self._decides = False
        self._said: list[tuple[str, str]] = []  # sentences said while it ran, not yet heard: (who, text)
        self._wake = threading.Event()  # an answer, Start or something said
        self._answer: tuple[str, str] | None = None
        self._approved = False
        self._approved_keys: set = set()
        self._command = False  # the plan proposed is a slash command: no model, unless something is said while it runs
        self._unstarted = False  # only reads so far, and nobody pressed Start: anything more waits for it
        self._page = ""  # who the steps are done as: the page that pressed Start
        self._planned_s = 0.0
        self.last: P.StepReport | None = None  # how the latest step of this plan went
        self.lookout: Lookout | None = None  # what it keeps an eye on beside a task (lookout.py); the server sets it
        self._over = threading.Event()  # no plan is running, and the last one is let go of
        self._over.set()

    # ---------- the conversation ----------
    def say(self, page: str, by: str, text: str, lang: str, chat: str = "", photo: str = "", replaces: int | None = None, about: bool = False) -> str | None:
        """A sentence from someone, in the conversation `chat` (empty: the one going on): a new task, or something the running plan
        should hear. `photo`: one they sent with it. `replaces`: the line it is said instead of. `about`: it only asks about the
        robot (addressed.py): answered, and nothing moves for it. None when taken, else the note code of why not."""
        if not self.models.ready:
            return "no_model"
        text = text.strip()[:500]
        with self._lock:
            live = self.live
            if live is not None and live.state == "planning":
                return "command_running"
            chat = chat or self.chats.pick()
            running = live is not None and live.state == "running"
            if replaces is not None and (c := self.chats.get(chat)) is not None and replaces == C.last_said(c.turns):
                self.chats.replace_from(chat, replaces)
                if running and live.chat == chat:  # planned anew, from where the robot is now
                    self._halt("replaced")
                    threading.Thread(target=self._again, args=(page, text, by, chat, photo, lang), daemon=True, name="assistant-again").start()
                    return None
            if running and (about or live.chat != chat):  # answered beside the task, which goes on
                line = self._turn("person", text, by=by, photo=photo or None, uploaded=bool(photo), chat=chat)
                self.live = self.live.model_copy(update={"asides": [*self.live.asides, chat]})
                threading.Thread(target=self._aside, args=(text, chat, line, lang, about), daemon=True, name="assistant-aside").start()
                return None
            self.lang = lang
            if live is not None and live.state == "proposed" and not (live.chat == chat and (live.offer or YES.fullmatch(text) and not photo
                                                                                             and not _by_hand(live.steps) and self.go is not None)):
                self._drop_card()
            if not running:
                self._into(chat)
            line = self._turn("person", text, by=by, photo=photo or None, uploaded=bool(photo))
            waits = live is not None and live.chat == chat and not live.offer and not photo and (
                live.state == "proposed" or running and bool(live.change))
            if waits and YES.fullmatch(text) and not _by_hand(live.steps[live.at:]) and self.go is not None:
                threading.Thread(target=self._go_ahead, args=(page,), daemon=True, name="assistant-go").start()
                return None
            if running and not photo:
                if self._can_go_on(live, text):
                    self._talk.append((page, by, text, line))
                    if not self._talking:
                        self._talking = True
                        self.live = self.live.model_copy(update={"asides": [*self.live.asides, chat]})
                        threading.Thread(target=self._consider, args=(chat,), daemon=True, name="assistant-consider").start()
                    return None
                self._said.append((by, text))
                self._wake.set()
                return None
        if running:  # what the photo shows first, then the plan hears it
            threading.Thread(target=self._hear, args=(text, by, chat, line), daemon=True, name="assistant-hear").start()
            return None
        threading.Thread(target=self._plan, args=(page, text, by, line, about), daemon=True, name="assistant-plan").start()
        return None

    def _go_ahead(self, page: str) -> None:
        if not self.go(page):
            self._say(EARLIER.get(self.lang, EARLIER["en"])["cannot"])

    def _can_go_on(self, live: P.AssistantLive, text: str) -> bool:
        """With the lock held: a sentence said now need not stop the robot before it is thought over."""
        step = live.steps[live.at] if live.at < len(live.steps) else None
        return self._decides and live.phase == "step" and live.hold is None and not self._said and step is not None and step.do != "ask" and not HOLD.match(text)

    def _consider(self, chat: str) -> None:
        """Think over what was said while a step runs, which goes on meanwhile. The plan after that step is changed here; when the
        step itself is not wanted any more, or no answer can be used, the robot stops and the loop decides."""
        try:
            while True:
                with self._lock:
                    talk, live = list(self._talk), self.live
                    if live.state != "running" or self._stopped():
                        break
                    self.live = live.model_copy(update={"asks": live.asks + 1})
                heard = [(by, text) for _, by, text, _ in talk]
                got = self._beside(live, heard) if live.asks < self._most(live)[1] else None
                if isinstance(got, str):
                    with self._lock:
                        if got:
                            self._turn("assistant", got, chat=chat)
                        del self._talk[:len(talk)]
                        if self._talk:
                            continue
                        self._considered(chat)
                        return
                with self._lock:
                    now = self.live
                    if now.state != "running" or self._stopped():
                        break
                    if len(self._talk) > len(talk) or now.at != live.at:
                        continue  # more was said, or the robot is a step further: thought over once more
                    if got is None or not self._change_ahead(*got):
                        self._said.extend(heard)
                    self._talk.clear()
                    self._considered(chat)
                    return
        except Exception:  # never leave the loop waiting for this
            with self._lock:
                self._said.extend((by, text) for _, by, text, _ in self._talk)
                self._talk.clear()
                self._considered(chat)
            raise
        with self._lock:
            left = list(self._talk)
            self._talk.clear()
            self._considered(chat)
        if left and not self._stopped():  # the task was over before it was thought over: a sentence like any other
            self._over.wait(30)
            page, by, text, line = left[-1]
            self._plan(page, " / ".join(t for *_, t, _ in left), by, line)

    def _considered(self, chat: str) -> None:
        """With the lock held."""
        self._talking = False
        asides = list(self.live.asides)
        if chat in asides:
            asides.remove(chat)
        self.live = self.live.model_copy(update={"asides": asides})
        self._wake.set()

    def _beside(self, live: P.AssistantLive, heard: list[tuple[str, str]]) -> tuple[str, P.AssistantPlan] | str | None:
        """The decision model's answer to `heard`, and its plan, when the step running goes on; None when it does not, or nothing can
        be made of the answer; only what to say when it was a question the photos answer."""
        ctx = self._told(live.chat)
        system, situation = self._prompt(live, list(self._reports), heard, ctx)
        asked, shots = heard[-1][1], ctx.get("photos", [])
        latest = [n for n, s in enumerate(shots, 1) if s.split("/")[0] == shots[-1].split("/")[0]][-SEEN_MOST:]
        if len(heard) == 1 and latest and SEEN.search(asked) and not SEEN_NOT.search(asked):
            try:
                return self._from_photos(live, [P.AssistantStep(do="see_photo", photo=n, shot=shots[n - 1], question=asked) for n in latest], system, situation)
            except (ModelFailed, OSError, ValueError, AttributeError):
                return None
        situation += BESIDE.format(n=live.at + 1, step=_step_json(live.steps[live.at]))
        try:
            answer = self.models.ask("decide", system, situation)
            doc = json.loads(answer)
            plan = checked(answer, ctx, self._most(live)[0])
            looks = [s for s in plan.steps if s.do == "see_photo"]
            if looks and not plan.problem and all(s.do in ("see_photo", "home") for s in plan.steps):  # nothing the robot has to stop for
                return self._from_photos(live, looks, system, situation)
            if doc.get("go_on") is not True and not plan.problem and (plan.steps or doc.get("done") is True):
                self._ready = (live.at, heard, answer)
            if doc.get("go_on") is not True or plan.problem or plan.steps and self.cannot(plan.steps):
                return None
            return answer, plan
        except (ModelFailed, OSError, ValueError, AttributeError):
            return None

    def _from_photos(self, live: P.AssistantLive, looks: list[P.AssistantStep], system: str, situation: str) -> str | None:
        """What the conversation's photos answer, while the robot goes on with its step."""
        found = []
        for s in looks:
            if self._stopped():
                return None
            rep = self.do(self._page, s, self._stopped, live.task)
            if not s.question and rep.result == "ok":
                self._say("", photo=s.shot)
            found.append(f"photo {s.photo}: {rep.found or rep.note}")
        if not any(s.question for s in looks):
            return ""
        doc = json.loads(self.models.ask("decide", system, situation + LOOKED.format(found="\n".join(found))))
        return str(doc.get("reply") or "")

    def _change_ahead(self, answer: str, plan: P.AssistantPlan) -> bool:
        """With the lock held: put `answer` into the plan after the step running."""
        live = self.live
        doc = json.loads(answer)
        cut = live.at + 1
        steps = live.steps[:cut]
        items = todo.changed(live.items, answer, self._reports, live.goal)
        ahead = live.steps[cut:]
        if items and not live.items:  # one thing became two: what was planned is for the first
            steps, ahead = ([s if s.item else s.model_copy(update={"item": 1}) for s in part] for part in (steps, ahead))
        if doc.get("same") is not True and "steps" in doc:
            ahead = self._new_steps(plan.steps, live.steps[cut:], items)
        gone = {n for n, i in enumerate(items, 1) if i.state == "dropped"}
        ahead = [s for s in ahead if s.item not in gone]
        running = steps[-1]
        if running.item in gone or set(todo.without_step(items, [running, *ahead])) - set(todo.without_step(live.items, live.steps[live.at:])):
            return False  # something would be left out: the loop decides, which asks again for it
        reply = plan.reply
        self.live = live.model_copy(update={"items": items, "steps": [*steps, *ahead], **({"find_out": ""} if items else {})})
        self._due = (reply or "the plan changed") if self._needs_start(ahead) else ""
        if self._due and not self._by_itself(self._page, ahead):
            self.live = self.live.model_copy(update={"change": self._due, "hands_off": _hands_off(ahead)})
        elif live.change:
            self.live = self.live.model_copy(update={"change": ""})
        if reply:
            self._turn("assistant", reply)
        self._keep_card("running")
        return True

    def _thought_over(self) -> None:
        """Wait until what was said while the step ran is dealt with."""
        while self._talking and not self._stopped():
            self._wake.wait(0.2)
            self._wake.clear()

    def _most(self, live: P.AssistantLive) -> tuple[int, int]:
        """Steps and model calls this task may take: a long list is given more."""
        n = len(live.items)
        return max(self.limits.max_steps, todo.STEPS_EACH * n), max(self.limits.max_asks, todo.ASKS_EACH * n)

    def _hear(self, text: str, by: str, chat: str, line: int) -> None:
        said = self._sent(text, chat, line)
        with self._lock:
            self._said.append((by, said))
        self._wake.set()

    def _again(self, page: str, text: str, by: str, chat: str, photo: str, lang: str) -> None:
        """The running plan's sentence is said another way: that plan ends first."""
        self._over.wait(30)
        self.say(page, by, text, lang, chat, photo)

    def _aside(self, text: str, chat: str, line: int, lang: str, about: bool = False) -> None:
        """A sentence of another conversation than the running task's: a question is answered, a task has to wait."""
        try:
            plan = self.plan(self._sent(text, chat, line) + (ONLY_ASKS if about else ""), lang, chat, line)
            words = CHAT_SAID.get(lang, CHAT_SAID["en"])
            on = self.live.chat if self.live is not None and self.live.state == "running" else ""
            title = c.title if on and (c := self.chats.get(on)) is not None else ""
            with self._lock:
                if plan.problem:
                    self._fault(chat, line, plan.problem)
                else:
                    kept = self._to_remember(text, plan.remember, chat, line, lang)
                    said = words["only_asked"] if about and plan.steps else (words["busy"].format(title=title) if title else words["busy_other"]) if plan.steps else plan.reply
                    said = self._forgotten(plan.forget, lang) or said
                    if said or kept:
                        self._turn("assistant", said, chat=chat, **kept)
        finally:
            with self._lock:
                if self.live is not None and chat in self.live.asides:
                    left = list(self.live.asides)
                    left.remove(chat)
                    self.live = self.live.model_copy(update={"asides": left})

    def _into(self, chat: str) -> None:
        """With the lock held: what is shown is `chat`, unless a plan of another conversation is on."""
        if self.live is None or self.live.chat != chat:
            c = self.chats.get(chat)
            self.live = P.AssistantLive(steps=[], at=0, state="idle", chat=chat, turns=c.turns[-TURNS_KEPT:] if c is not None else [])
            self._card = None

    def _turn(self, who: str, text: str, by: str = "", photo: str | None = None, taken: float | None = None,
              opens: str | None = None, chat: str | None = None, **more) -> int:
        """Add a line to the conversation (with the lock held); its number."""
        live = self.live or P.AssistantLive(steps=[], at=0, state="idle")
        chat = live.chat if chat is None else chat
        turn = P.AssistantTurn(at=time.time(), who=who, by=by, text=text[:1000], photo=photo,
                               taken=(taken or time.time()) if photo else None, opens=opens, **more)
        if chat:
            turn = self.chats.add(chat, turn, seen=who == "person" or self._seen(chat))
        if chat == live.chat:
            self.live = live.model_copy(update={"turns": [*live.turns, turn][-TURNS_KEPT:]})
        return turn.id

    def _seen(self, chat: str) -> bool:
        return chat in self.views.values()

    def _fault(self, chat: str, line: int, why: str) -> None:
        """With the lock held: nothing came of a sentence."""
        if chat:
            self.chats.change(chat, line, why=why)

    def _set(self, **change) -> None:
        with self._lock:
            if self.live is not None:
                self.live = self.live.model_copy(update=change)

    def _say(self, text: str, photo: str | None = None, taken: float | None = None, **more) -> None:
        if text or more:
            with self._lock:
                self._turn("assistant", text, photo=photo, taken=taken, **more)

    # ---------- the plan as the conversation keeps it ----------
    def _add_card(self, text: str, steps: list[P.AssistantStep], state: str = "proposed", photo: str | None = None,
                  taken: float | None = None, **more) -> None:
        """What it says about a plan, with the plan."""
        with self._lock:
            live = self.live
            assert live is not None
            card = P.AssistantCard(task=live.task, steps=steps, state=state, by=live.by, items=live.items)
            self._card = self._turn("assistant", text, photo=photo, taken=taken, plan=card if live.chat else None, **more)

    def _keep_card(self, state: str, why: str = "") -> None:
        """With the lock held: the plan as it is now, in its conversation."""
        live = self.live
        if live is not None and live.chat and self._card:
            self.chats.change(live.chat, self._card, plan=P.AssistantCard(
                task=live.task, steps=live.steps, state=state, why=why, by=live.by, items=live.items))

    def _drop_card(self) -> None:
        """With the lock held: the plan proposed is not wanted; an offer leaves only what was said."""
        live = self.live
        if live is not None and live.offer and live.chat and self._card:
            self.chats.change(live.chat, self._card, plan=None)
        else:
            self._keep_card("stopped", "not_started")
        self._card = None

    # ---------- pages ----------
    def view(self, page: str, chat: str) -> None:
        """Page `page` shows `chat` now (empty: none). Opening another one takes it back to Start each time."""
        with self._lock:
            if self.chats.get(chat) is None:
                self.views.pop(page, None)
            else:
                self.views[page] = chat
                if self.chats.get(chat).unread:
                    self.chats.update(chat, unread=False)
            if chat:
                self._auto = {(p, c) for p, c in self._auto if p != page or c == chat}

    def gone(self, page: str) -> None:
        with self._lock:
            self.views.pop(page, None)
            self._auto = {(p, c) for p, c in self._auto if p != page}

    def auto(self, page: str, chat: str, on: bool) -> None:
        """Plans of this page's sentences in `chat` start by themselves, or by Start."""
        with self._lock:
            (self._auto.add if on else self._auto.discard)((page, chat))
            if self.live is not None and self.live.chat == chat and page == self._page:
                self._by_auto = on

    def _by_itself(self, page: str, steps: list[P.AssistantStep]) -> bool:
        """What goes on without anybody there (an order, the sentry, a guard) is started by a person, always."""
        return self._is_auto(page) and not _by_hand(steps)

    def _is_auto(self, page: str) -> bool:
        live = self.live
        return live is not None and bool(live.chat) and ((page, live.chat) in self._auto or live.state == "running" and self._by_auto)

    # ---------- slash commands (commands.py) ----------
    def note(self, by: str, typed: str, answer: str, opens: str | None = None, chat: str = "") -> None:
        """A command that was only answered: whatever runs goes on."""
        with self._lock:
            chat = chat or self.chats.pick()
            if self.live is None or self.live.state not in ("running", "planning", "proposed"):
                self._into(chat)
            self._turn("person", typed, by=by, chat=chat)
            self._turn("assistant", answer, opens=opens, chat=chat)

    def clear(self) -> str:
        """A new conversation; a plan running goes on in its own, one proposed is dropped."""
        with self._lock:
            live, new = self.live, self.chats.new()
            if live is None or live.state not in ("running", "planning"):
                if live is not None and live.state == "proposed":
                    self._drop_card()
                self.live = None
                self._into(new)
            return new

    def propose(self, by: str, typed: str, step: P.AssistantStep, lang: str, chat: str = "") -> bool:
        """A command as a plan of one step, to be started at once and run without a model. False while another runs."""
        with self._lock:
            if self.live is not None and self.live.state in ("running", "planning"):
                return False
            if self.live is not None and self.live.state == "proposed":
                self._drop_card()
            self.lang = lang
            self._into(chat or self.chats.pick())
            self._goal_line, self._one_look = self._turn("person", typed, by=by), False
            self.live = self.live.model_copy(update={
                "state": "proposed", "goal": typed, "steps": [step], "at": 0, "why": "", "by": by, "offer": False, "hands_off": False, "find_out": "", "known": "",
                "task": time.strftime("%Y%m%d-%H%M%S"), "asks": 0, "question": None, "change": ""})
            self._command, self._card = True, None
        return True

    # ---------- what it is asked to remember ----------
    def _to_remember(self, text: str, what: str, chat: str, line: int, lang: str) -> dict:
        """With the lock held: keep it when they asked for that, else the page asks them. What the answering line says of it."""
        what = " ".join(what.split())[:200]
        if not what or not chat or any(m.text.casefold() == what.casefold() for m in self.memory.all()):
            return {}
        if not TOLD_TO.search(text):
            return {"remember": what, "remember_state": "asked"}
        by = next((t.by for t in self.chats.get(chat).turns if t.id == line), "") if self.chats.get(chat) else ""
        if self.memory.put(what, by) is None:
            self._turn("assistant", CHAT_SAID.get(lang, CHAT_SAID["en"])["no_memory"], chat=chat)
            return {}
        return {"remember": what, "remember_state": "kept"}

    @staticmethod
    def _promises(got: P.AssistantPlan) -> bool:
        """It says it goes and does something, and has no step for it (2026-12-29: "I will go to the second floor and check", and nothing came)."""
        return not got.problem and not got.steps and not got.go and not got.remember and PROMISES.search(got.reply) is not None

    def _forgotten(self, ids: list[str], lang: str) -> str:
        """Forget these: what the answer says of it, in the cockpit's own words (2026-12-29: the model said it had, and it was still there)."""
        gone = [m.text for m in self.memory.all() if m.id in ids and self.memory.remove(m.id)]
        return CHAT_SAID.get(lang, CHAT_SAID["en"])["forgot"].format(what="; ".join(gone) if lang == "en" else "；".join(gone)) if gone else ""

    def offered_memory(self, chat: str, line: int, keep: bool, by: str) -> str | None:
        """The answer to "shall I remember that?"; None when taken."""
        c = self.chats.get(chat)
        t = next((t for t in c.turns if t.id == line), None) if c is not None else None
        if t is None or t.remember_state != "asked":
            return "gone"
        if keep and self.memory.put(t.remember, by) is None:
            return "full"
        self.chats.change(chat, line, remember_state="kept" if keep else "no")
        return None

    # ---------- what the models are told of the conversation ----------
    def _said_before(self, chat: str, upto: int = 0, chars: int = C.MODEL_CHARS) -> tuple[str, list[str]]:
        """The conversation before line `upto` (0: all of it) as the models get it, and its photos."""
        c = self.chats.get(chat) if chat else None
        turns = list(c.turns) if c is not None else list(self.live.turns) if self.live is not None else []
        if upto:
            turns = [t for t in turns if t.id < upto]
        return C.for_model(turns, c.summary if c is not None else "", c.summed if c is not None else 0, chars), C.photos(turns)

    def _told(self, chat: str, upto: int = 0) -> dict:
        """The context, with the photos of the conversation to look at again and what is remembered."""
        ctx = self.context()
        c = self.chats.get(chat) if chat else None
        shots = C.photos([t for t in c.turns if not upto or t.id <= upto]) if c is not None else []
        if shots and self.models.can_look():
            ctx = ctx | {"photos": shots, "dos": [*ctx.get("dos", ()), "see_photo"],
                         "actions": [*ctx.get("actions", ()), SEE_PHOTO.format(n=len(shots), k=next(i for i, s in enumerate(shots, 1) if s.split("/")[0] == shots[-1].split("/")[0]))]}
        return ctx

    def _remembered(self) -> str:
        items = self.memory.all()
        return MEMORY.format(lines="\n".join(f"- {m.text}" for m in items)) if items else ""

    def _sent(self, text: str, chat: str, line: int) -> str:
        """The sentence, with what the photo sent with it shows."""
        c = self.chats.get(chat)
        t = next((t for t in c.turns if t.id == line), None) if c is not None else None
        if t is None or not t.uploaded or not t.photo or not self.models.can_look():
            return text
        try:
            about = str(json.loads(self.models.ask("look", ABOUT, text, [(self.photos / t.photo).read_bytes()])).get("about") or "")[:300]
        except (ModelFailed, OSError, ValueError, AttributeError):
            about = ""
        with self._lock:
            self.chats.change(chat, line, about=about)
        return SENT.format(text=text, n=len(C.photos([x for x in c.turns if x.id <= line])), about=about or "it could not be made out")

    def _sum_up(self, chat: str) -> None:
        """Once a conversation has grown long, the models get its older part summed up."""
        c = self.chats.get(chat) if chat else None
        got = C.to_sum_up(c) if c is not None else None
        if got is None or chat in self._summing:
            return
        self._summing.add(chat)

        def work():
            try:
                lines = C.for_model([t for t in c.turns if t.id <= got[1]], c.summary, c.summed, 20000)
                said = str(json.loads(self.models.ask("decide", SUM_UP.format(language=LANGUAGES.get(self.lang, "English")), lines)).get("summary") or "")
                if said:
                    self.chats.update(chat, summary=said[:2000], summed=got[1])
            except (ModelFailed, OSError, ValueError, AttributeError) as e:  # the latest lines go to the models as they are
                print(f"{time.strftime('%H:%M:%S')} assistant: no summary: {type(e).__name__}", flush=True)
            finally:
                self._summing.discard(chat)
        threading.Thread(target=work, daemon=True, name="assistant-sum-up").start()

    # ---------- planning ----------
    def _plan(self, page: str, text: str, by: str, line: int = 0, about: bool = False) -> None:
        """A sentence made into a plan, or answered. Whatever goes wrong in here, it does not stay planning, where it
        would take no other sentence."""
        self._planning = mine = object()
        try:
            self._plan_it(mine, page, text, by, line, about)
        except Exception as e:  # noqa: BLE001  a bug, or a disk that is full
            print(f"{time.strftime('%H:%M:%S')} assistant: planning failed:\n{traceback.format_exc()}", flush=True)
            with self._lock:
                if self._planning is mine:
                    self._not_planned("model_failed" if isinstance(e, OSError) else "bad_answer")
        finally:
            with self._lock:
                if self._planning is mine:
                    self._planning = None

    def _not_planned(self, why: str) -> None:
        """With the lock held: nothing comes of the sentence being planned; an answer to it that is still to come is
        dropped."""
        self._planning = None
        live = self.live
        if live is not None and live.state == "planning":
            self.live = live.model_copy(update={"state": "failed", "why": why, "steps": [], "offer": False})
            self._fault(live.chat, self._goal_line, why)

    def _plan_it(self, mine: object, page: str, text: str, by: str, line: int, about: bool) -> None:
        task = time.strftime("%Y%m%d-%H%M%S")
        was = self.live
        offered = was if was is not None and was.state == "proposed" and was.offer else None
        self._command, self._goal_line, self._one_look = False, line, False
        self._set(state="planning", offer=False, find_out="", known="", items=[], goal=text, steps=[], at=0, why="", by=by, question=None, change="", task=task,
                  asks=1, phase="step")
        chat = was.chat if was is not None else ""
        asked = self._sent(text, chat, line)
        plan = self.plan(OFFERED.format(goal=offered.goal, steps=[_step_json(s) for s in offered.steps], text=asked)
                         if offered else asked + (ONLY_ASKS if about else ""), self.lang, chat, line)
        if self._planning is not mine:  # stopped meanwhile
            return
        if about and (plan.go or not all(s.do in _reads() for s in plan.steps)):
            plan = P.AssistantPlan(reply=CHAT_SAID.get(self.lang, CHAT_SAID["en"])["only_asked"], steps=[])
        if offered:
            with self._lock:
                self._drop_card_of(offered)
        if offered and plan.go and self.go is not None:
            self._set(state="proposed", offer=True, goal=offered.goal, steps=offered.steps, task=offered.task)
            self._add_card("", offered.steps)
            if not self.go(page):
                self._say(EARLIER.get(self.lang, EARLIER["en"])["cannot"])
            return
        if plan.problem:  # the page says why: the model failed, its answer made no sense, a place not saved
            print(f"{time.strftime('%H:%M:%S')} assistant: no plan: {plan.problem}: {plan.detail[:300]}", flush=True)
            with self._lock:
                self._fault(chat, line, plan.problem)
            self._set(state="failed", why=plan.problem, steps=[])
            return
        with self._lock:
            kept = self._to_remember(text, plan.remember, chat, line, self.lang)
            if forgot := self._forgotten(plan.forget, self.lang):
                plan = plan.model_copy(update={"reply": f"{forgot} {plan.reply}" if plan.steps else forgot})
        if not plan.steps:  # a question, or something it cannot do: the answer is the reply
            self._say(plan.reply, **kept)
            self._set(state="idle", steps=[])
            self._sum_up(chat)
            return
        if self.docked():
            if all(s.do == "home" for s in plan.steps):  # nothing to start
                self._say(CHAT_SAID.get(self.lang, CHAT_SAID["en"])["at_dock"], **kept)
                self._set(state="idle", steps=[])
                return
            plan = plan.model_copy(update={"steps": _stays(plan.steps)})
        elif [s.do for s in plan.steps] == ["guard"] and not plan.steps[0].place and HERE.search(text) and (at := self.pose()) is not None:
            # "guard where you are": without a place it would guard from its dock
            here = {"x": round(at[0], 3), "y": round(at[1], 3), "yaw": round(at[2], 4), "name": HERE_NAME.get(self.lang, HERE_NAME["en"])}
            plan = plan.model_copy(update={"steps": [plan.steps[0].model_copy(update=here)]})
        if plan.recent and self._from_earlier(plan.steps, task):
            return
        if chat:
            self.chats.name_by(chat, line)
        steps, self._one_look = self._in_place(plan.steps), [s.do for s in plan.steps if s.do != "home"] == ["look"]
        if all(_free(s) for s in steps):
            plan = plan.model_copy(update={"steps": steps})
        if self._planning is not mine:  # its answer took a while to write down
            return
        self._set(items=plan.items)
        self._add_card("\n".join(x for x in (plan.reply, self.ways(plan.steps, self.lang)) if x), plan.steps, **kept)
        if all(_free(s) for s in plan.steps):  # a question for the records, a look from where it stands: nothing to start
            self._set(find_out=plan.find_out)
            with self._lock:
                if self._planning is not mine:
                    return
                self._begin(text, plan.steps, by, task)
                self._unstarted, self._page, self._by_auto = True, page, (page, chat) in self._auto
            self._run(True)
            return
        with self._lock:
            if self._planning is not mine:
                self._drop_card()
                return
            self.live = self.live.model_copy(update={"state": "proposed", "steps": plan.steps, "hands_off": _hands_off(plan.steps),
                                                     "find_out": plan.find_out})
        if self._by_itself(page, plan.steps) and self.go is not None:
            self._go_ahead(page)

    def _in_place(self, steps: list[P.AssistantStep]) -> list[P.AssistantStep]:
        """The looks among them that do nothing to the robot held to that: they do not turn the light on after all."""
        return [s.model_copy(update={"lamp": False}) if s.do == "look" and self.still(s) else s for s in steps]

    def _drop_card_of(self, offered: P.AssistantLive) -> None:
        """With the lock held: the offer was answered; its line keeps what it said, without the plan."""
        if offered.chat and self._card:
            self.chats.change(offered.chat, self._card, plan=None)
        self._card = None

    def _from_earlier(self, steps: list[P.AssistantStep], task: str) -> bool:
        """Answer a question about one place from the photos there are of it, and offer to go and look now. False when
        this is no such question or the photos could not be asked: it is then proposed as any plan."""
        if (self.earlier is None or self.limits.photo_hours <= 0
                or [s.do for s in steps if s.do != "home"] != ["goto", "look"]):
            return False
        goto, look = (s for s in steps if s.do != "home")
        try:
            got = self.earlier(goto.place or "", look.question or "", task, self.limits.photo_hours)
        except Exception as e:  # noqa: BLE001  the way it was: go and look
            print(f"{time.strftime('%H:%M:%S')} assistant: no answer from earlier photos: {type(e).__name__}: {e}", flush=True)
            return False
        words = EARLIER.get(self.lang, EARLIER["en"])
        kind = "none" if got.at is None else "seen" if got.answer else "unseen"
        when, ago = said_when(got.at, time.time(), words) if got.at is not None else ("", "")
        self._add_card(words[kind].format(answer=got.answer, place=goto.name, when=when, ago=ago), steps,
                       photo=f"{task}/{got.photo}" if got.photo else None, taken=got.at)
        self._set(state="proposed", steps=steps, offer=True, hands_off=False, find_out=look.question if self.limits.rethink else "")
        return True

    def plan(self, text: str, lang: str, chat: str = "", line: int = 0) -> P.AssistantPlan:
        """The planning model's plan for `text` (also --check-commands), said in `chat` as its line `line`: nothing runs."""
        if not self.models.ready:
            return P.AssistantPlan(reply="", steps=[], problem="no_model")
        ctx = self._told(chat, line)
        system = PLAN.format(language=LANGUAGES.get(lang, "English"), terms=TERMS.get(lang, TERMS["en"]), max_steps=self.limits.max_steps, **_lines(ctx))
        system += todo.PLAN_LIST.format(language=LANGUAGES.get(lang, "English"), each=todo.STEPS_EACH)
        system += (FIND_PLAN if self.limits.rethink else "") + self._remembered()
        if TOLD_TO.search(text) or LASTING.search(text):
            system += REMEMBER
        kept = self.memory.all() if FORGETS.search(text) else None
        if kept is not None:
            system += FORGET.format(lines="\n".join(f"{i}. {m.text}" for i, m in enumerate(kept, 1)) or "(nothing)")
        system += NOW.format(**_now(ctx))
        asked = self._with_history(text, chat, line)
        try:
            answer = self.models.ask("plan", system, asked)
            got = checked(answer, ctx, self.limits.max_steps)
            if not got.problem and not got.steps and json.loads(answer).get("not_saved") is True and (name := self._sounds_like(text, ctx)):
                return P.AssistantPlan(reply=MEANT.get(lang, MEANT["en"]).format(name=name), steps=[])
            if got.problem == "bad_answer":
                got = checked(self.models.ask("plan", system, asked + UNUSABLE.format(why=got.detail or got.problem)), ctx, self.limits.max_steps)
            if not got.problem and not got.steps and NONE_ON.search(got.reply) and MODE_ON.search(now := str(ctx.get("now", ""))):
                got = checked(self.models.ask("plan", system, asked + ONE_IS_ON.format(reply=got.reply, now=now)), ctx, self.limits.max_steps)
            if self._promises(got):
                got = checked(self.models.ask("plan", system, asked + PROMISED.format(reply=got.reply)), ctx, self.limits.max_steps)
                if self._promises(got):
                    return P.AssistantPlan(reply=CHAT_SAID.get(lang, CHAT_SAID["en"])["only_asked"], steps=[])
            bad = self.cannot(got.steps) if not got.problem else None
            if bad is None and (name := self._unasked(got.steps, asked, ctx)):
                got = checked(self.models.ask("plan", system, NOT_NAMED.format(asked=asked, steps=[_step_json(s) for s in got.steps], name=name, now=ctx.get("now", "unknown"))),
                              ctx, self.limits.max_steps)
                if not got.problem and (self._unasked(got.steps, asked, ctx) or self._promises(got)):
                    return P.AssistantPlan(reply=MEANT_TO_GO.get(lang, MEANT_TO_GO["en"]).format(name=name), steps=[])
                bad = self.cannot(got.steps) if not got.problem else None
            if bad is None:
                return got.model_copy(update={"forget": _meant(answer, kept)}) if kept else got
            if bad.place and bad.place.casefold() not in text.casefold():  # it chose the place, not they: it may choose again
                again = CANNOT.format(asked=asked, steps=[_step_json(s) for s in got.steps], why=bad.said("en"))
                got = checked(self.models.ask("plan", system, again), ctx, self.limits.max_steps)
                if not got.problem and got.steps and self.cannot(got.steps) is None:
                    return got
        except (ModelFailed, OSError, ValueError) as e:
            return P.AssistantPlan(reply="", steps=[], problem="model_failed", detail=f"{type(e).__name__}: {e}")
        return P.AssistantPlan(reply=bad.said(lang), steps=[])  # in the cockpit's words, which promise nothing

    def _unasked(self, steps: list[P.AssistantStep], asked: str, ctx: dict) -> str:
        """The name of the only place these steps go to, when nobody named it in what was said (`asked`, the conversation so far
        with it), remembered or asked the robot to go anywhere; "" otherwise."""
        places = {s.place for s in steps if s.do == "goto"}
        if len(places) != 1 or SENT_OFF.search(self._now_said(asked)):
            return ""
        name, note = next(((n, note) for i, n, note in ctx.get("places", []) if i in places), ("", ""))
        said = _bits(asked + " " + " ".join(m.text for m in self.memory.all()))
        if not name or _bits(f"{name} {note}") & said:
            return ""
        print(f"{time.strftime('%H:%M:%S')} assistant: nobody named {name}: not going there unasked", flush=True)
        return name

    @staticmethod
    def _now_said(asked: str) -> str:
        return asked.rsplit("They say now: ", 1)[-1]

    def _sounds_like(self, text: str, ctx: dict) -> str:
        """The saved place whose name sounds like what was heard or typed as another; "" for none."""
        names = [n for _, n, _ in ctx.get("places", [])]
        try:
            got = str(json.loads(self.models.ask("listen", SOUNDS.format(places=", ".join(names)), text)).get("place") or "")
        except (ModelFailed, OSError, ValueError, AttributeError):
            return ""
        return got if got in names and got not in text else ""

    def _with_history(self, text: str, chat: str = "", line: int = 0) -> str:
        """What they say now, after the conversation so far: "the printer" may answer a question."""
        if text.startswith("[You were asked:"):
            return text
        if chat:
            before, _ = self._said_before(chat, line)
        else:  # asked without a conversation (tools/assistant_exam.py): the lines in `live`
            turns = list(self.live.turns) if self.live is not None else []
            while turns and turns[-1].who == "person" and turns[-1].text == text[:1000]:
                turns.pop()  # what they say now
            before = C.for_model(turns)
        if not before:
            return text
        notes = (OLD_LINES if re.search(r"^(they|you) \(\d", before, re.M) else "") + (PHOTO_LINES if "[photo " in before else "")
        return HISTORY.format(turns=before, text=text).replace("\n", "\n" + notes, 1)

    # ---------- running ----------
    def start(self, page: str, by: str) -> str | None:
        """Start the plan proposed, or the big change the running one waits for. None when started."""
        with self._lock:
            live = self.live
            if live is not None and live.state == "running" and (live.phase == "waiting_start" or live.change):
                if self._unstarted:
                    self._page = page
                if live.phase == "waiting_start":
                    self._approved = True
                    self._wake.set()
                else:  # before the step running is over: then it goes on without waiting
                    self._agreed()
                return None
            if live is None or live.state != "proposed" or not live.steps:
                return "unknown_plan"
            self._begin(live.goal, live.steps, by, live.task)
            self._by_auto = (page, live.chat) in self._auto
            self._page, self._unstarted = page, live.hands_off  # nothing moves with this Start: what does waits for its own
            command, self._command = self._command, False
        threading.Thread(target=self._run, args=(not command, command), daemon=True, name="assistant").start()
        return None

    def wait(self) -> None:
        """Until the plan run() set going is over."""
        self._over.wait()

    def run(self, page: str, steps: list[P.AssistantStep], by: str, goal: str = "", lang: str | None = None) -> bool:
        """Run `steps` now, as page `page`, without asking a model (an agent's or the fleet's plan): a step that
        fails ends it. False while another plan runs."""
        with self._lock:
            if self.live is not None and self.live.state in ("running", "planning"):
                return False
            self.lang = lang or self.lang
            if self.live is not None and self.live.state == "proposed":
                self._drop_card()
            self.live, self._card = None, None  # of no conversation
            self._begin(goal, steps, by, time.strftime("%Y%m%d-%H%M%S"))
            self.live = self.live.model_copy(update={"find_out": "", "known": "", "items": []})
            self._page, self.last, self._by_auto, self._one_look = page, None, False, False
        threading.Thread(target=self._run, args=(False,), daemon=True, name="assistant").start()
        return True

    def reports(self) -> list[tuple[P.AssistantStep, P.StepReport]]:
        """How the steps of the latest task went."""
        return list(self._reports)

    def _begin(self, goal: str, steps: list[P.AssistantStep], by: str, task: str) -> None:
        """With the lock held."""
        self._stop.clear()
        self._over.clear()
        self._stop_why = ""
        self._said.clear()
        self._talk.clear()
        self._reports: todo.Reports = []
        self._ready: tuple[int, list, str] | None = None  # an answer that waits for the step running to stop: (step, what was said, answer)
        self._holding = False  # told to wait: it stands until somebody says to go on, or says something else to do
        self._due = ""  # a change made while a step ran that waits for Start once that step is over
        self._decides = False
        self._wake.clear()
        self._approved = self._unstarted = False
        self._approved_keys = {_key(s) for s in steps}
        self._planned_s = _estimate(steps)
        live = self.live or P.AssistantLive(steps=[], at=0, state="idle")
        self.live = live.model_copy(update={
            "goal": goal, "steps": [s.model_copy(update={"status": "todo", "reason": "", "note": ""}) for s in steps], "at": 0,
            "state": "running", "phase": "step", "why": "", "by": by, "question": None, "change": "", "task": task, "hands_off": False, "offer": False,
            "asks": live.asks if live.state in ("proposed", "planning") else 0})
        if live.chat and not self._card:  # a command: no line of its own yet
            self._card = self._turn("assistant", "", plan=P.AssistantCard(task=task, steps=self.live.steps, state="running", by=by))
        self._keep_card("running")
        self._prune_photos()

    def stop(self, why: str = "cancelled") -> None:
        """End the plan running, or drop the one proposed."""
        with self._lock:
            live = self.live
            if live is None:
                return
            if live.state == "proposed":
                self._command = False
                self._drop_card()
                self.live = self.live.model_copy(update={"state": "idle", "steps": [], "offer": False})
                return
            if live.state == "planning":
                if why in ("cancelled", "estop"):  # taking the controls is no reason: the plan waits for Start
                    self._not_planned(why)
                return
        self._halt(why)

    def _halt(self, why: str) -> None:
        if self.live is not None and self.live.state == "running" and not self._stop.is_set():
            self._stop_why = why
            self._stop.set()
            self._wake.set()

    def sentence(self) -> str:
        """What the person said last."""
        live = self.live
        return next((t.text for t in reversed(live.turns if live else []) if t.who == "person"), live.goal if live else "")

    @property
    def left_waiting(self) -> bool:
        """Nobody pressed Start for the change of a plan that was under way: the robot is somewhere on the way."""
        return self.live is not None and self.live.why == "no_start" and not self._unstarted

    @property
    def stopping(self) -> bool:
        """Somebody stopped the plan (not only said something)."""
        return self._stop.is_set()

    def runs_for(self, page: str) -> bool:
        return self.live is not None and self.live.state == "running" and self._page == page

    def _stopped(self) -> bool:
        return self._stop.is_set()

    def _held(self) -> bool:
        """Stop the step running: somebody stopped the plan, or said something, or the lookout saw something."""
        return self._stop.is_set() or bool(self._said) or self._alarmed(cut=True)

    # ---------- what cannot wait (lookout.py) ----------
    def _alarmed(self, cut: bool = False) -> bool:
        """The lookout saw something; `cut`: and the step now is one that is cut short for it."""
        live = self.live
        return self.lookout is not None and self.lookout.wanted and (not cut or live is not None and live.at < len(live.steps)
                                                                     and live.steps[live.at].do in self.lookout.cuts)

    def _see_to(self, cut: P.AssistantStep | None = None) -> bool:
        """The task waits while the lookout looks again and, if need be, for a person. `cut`: the step cut short for it. False when the
        plan has ended."""
        assert self.lookout is not None
        how = self.lookout.see_to(self._page, cut)
        if self._stopped() or how != "on":  # the task is over: what was cut short does not go on
            self._set(steps=[s.model_copy(update={"status": {"todo": "skipped", "running": "stopped"}.get(s.status, s.status)}) for s in self.live.steps])
        if not self._stopped() and how != "on":  # back to the dock first
            live = self.live
            steps = live.steps
            home = P.AssistantStep(do="home")
            self._set(steps=[*steps, home.model_copy(update={"status": "running"})], at=len(steps), phase="step", change="", until=None)
            rep = self.do(self._page, home, self._stopped, live.task)
            self._mark(len(steps), rep.result, rep.reason)
            if not self._stopped():
                self._end(*{"home": ("stopped", "sent_home"), "nobody": ("failed", "nobody_came")}[how])
                return False
        if self._stopped():
            self._end("stopped", self._stop_why)
            return False
        return True

    def _run(self, decide: bool, command: bool = False) -> None:
        self._shelf_left: tuple[str, str] | None = None  # the shelf the last move of one left somewhere, and why
        try:
            if self.lookout is not None:
                self.lookout.begin()
            self._loop(decide, command)
        except Exception as e:  # noqa: BLE001  never leave a plan "running" with nothing running it
            self._end("failed", f"error: {type(e).__name__}")
            raise
        finally:
            if self.lookout is not None:
                self.lookout.end()
            if self._shelf_left and not self._stopped():  # it gave up on it: somebody has to look
                try:
                    text, photo = self.shelf_left(*self._shelf_left, self.live.task)
                    self._say(text, photo=f"{self.live.task}/{photo}" if photo else None)
                except Exception as e:  # noqa: BLE001  the plan is over either way
                    print(f"{time.strftime('%H:%M:%S')} assistant: telling about the shelf failed: {type(e).__name__}", flush=True)
            self.ended(self._page)
            self._over.set()
            if self.live is not None and self.live.chat:
                self._tell_over(self.live)
                self._sum_up(self.live.chat)

    def _tell_over(self, live: P.AssistantLive) -> None:
        """Nobody has the conversation open: what came of the task goes to the notification channels, but for automatic ones."""
        if live.why == "nobody_came" or self._by_auto or live.state == "stopped" and live.why != "low_battery" or self._seen(live.chat) or not self.limits.tell:
            return
        c = self.chats.get(live.chat)
        said = [t for t in c.turns if t.id > self._goal_line and t.who == "assistant" and not t.replaced] if c is not None else []
        text = next((t.text for t in reversed(said) if t.text and not (t.plan and t.plan.task == live.task)), "")
        self.tell("done" if live.state == "done" else "failed", live.chat, live.goal, text or live.why.replace("_", " "),
                  next((t.photo for t in reversed(said) if t.photo), None))

    def _tell_waiting(self, text: str) -> None:
        live = self.live
        if live is not None and live.chat and not self._seen(live.chat):
            self.chats.update(live.chat, unread=True)
            if self.limits.tell and not self._by_auto:
                self.tell("waiting", live.chat, live.goal, text, None)

    def _loop(self, decide: bool, command: bool = False) -> None:
        t0, done = time.monotonic(), 0
        reports, closings = self._reports, 0
        failed: Counter = Counter()
        while True:
            self._thought_over()
            if self._stopped():
                return self._end("stopped", self._stop_why)
            self._decides = decide
            if self._said and holding.is_wait(self._said[-1][1]) or self._holding and not self._said:
                since = time.monotonic()
                if not self._hold(reports):
                    return
                t0 += time.monotonic() - since  # not the task's own time
                continue
            live = self.live
            assert live is not None
            if self._said and command:
                decide = True  # a sentence said while a command runs: from here on it is a plan like any other
            if self._said and decide:
                if not self._decide(reports, said=True):
                    return
                continue
            if self._due:
                due, self._due = self._due, ""
                if not self._wait_start(due):
                    return
                continue
            if live.at >= len(live.steps):
                if live.items and decide and closings < PUSHES and any(i.state != "dropped" for i in live.items):  # what came of the list is told, and what is open done
                    closings += 1
                    if not self._decide(reports, closing=True):
                        return
                    continue
                return self._end("done", "")
            if done >= self._most(live)[0]:
                return self._end("failed", "max_steps")
            if time.monotonic() - t0 > self.limits.max_minutes * 60:
                return self._end("failed", "max_minutes")
            step = live.steps[live.at]
            self._mark(live.at, "running")
            rep = self.do(self._page, step, self._held, live.task)
            done += 1
            if self._alarmed() and not self._stopped():
                cut, since = rep.reason == "interrupted", time.monotonic()
                if not cut:
                    self._mark(self.live.at, rep.result, rep.reason)
                if not self._see_to(step if cut else None):
                    return
                t0 += time.monotonic() - since  # nobody's time but the emergency's
                if cut:  # the step again, or what was said meanwhile
                    self._mark(self.live.at, "todo")
                    continue
            self._thought_over()
            live = self.live
            if step.do in _modes():
                t0 += rep.seconds  # a whole job keeps its own time
                if rep.result == "ok":  # done: a model that puts it in once more waits for Start (it delivered twice)
                    self._approved_keys.discard(_key(step))
            if step.do == "look" and rep.result == "unsure" and sum(
                    s.do == "look" and s.question == step.question and r.result == "unsure" for s, r in reports) >= LOOKS - 1:
                rep = rep.model_copy(update={"found": rep.found + "\n" + LOOKED_ENOUGH.format(n=LOOKS)})
            reports.append((step, rep))
            self.last = rep
            if step.shelf:
                self._shelf_left = (step.shelf, rep.reason) if rep.result == "failed" and rep.reason in SHELF_LEFT else None
            status = {"ok": "ok", "failed": "failed", "unsure": "unsure", "stopped": "stopped"}[rep.result]
            self._mark(live.at, status, rep.reason if rep.result in ("failed", "stopped") else "",
                       rep.note if step.do in SHOWN else "")
            if live.items:
                self._set(items=todo.settled(live.items, live.steps[live.at + 1:], reports, decided=False))
            if step.do in ("look", "look_around", "locate") and rep.note:
                self._say(rep.note if rep.photos or self._one_look else rep.found.split("\n")[0], photo=f"{live.task}/{rep.photo}" if rep.photo else None,
                          **({"photos": [f"{live.task}/{p}" for p in rep.photos]} if len(rep.photos) > 1 else {}))
            if step.do == "goto" and rep.result == "failed" and rep.photo:
                self._say(WAY_SAID.get(self.lang, WAY_SAID["en"]).format(name=step.name or step.place), photo=f"{live.task}/{rep.photo}")
            if step.do == "see_photo" and not step.question and rep.result == "ok":
                self._say("", photo=step.shot)
            if step.do == "photo" and rep.photo:
                self._say(PHOTO_SAID.get(self.lang, PHOTO_SAID["en"]), photo=f"{live.task}/{rep.photo}")
            if step.do == "find" and rep.result == "ok" and not decide:  # no model to say what came of it
                self._say(rep.note, photo=f"{live.task}/{rep.photo}" if rep.photo else None)
            if self._stopped():
                return self._end("stopped", self._stop_why)
            if rep.reason in ("taken_over", "cancelled") and rep.result == "stopped":
                return self._end("stopped", rep.reason)  # a person took over: never asked about, never taken back
            if rep.reason == "interrupted" and self._said and (decide or command):
                continue  # heard at the top
            if not decide:
                if rep.result in ("failed", "stopped"):
                    return self._end("failed", rep.reason or "robot_error")
                self._set(at=live.at + 1)
                continue
            after = live.steps[live.at + 1] if live.at + 1 < len(live.steps) else None
            if step.do == "see_photo" and after is not None and after.do == "see_photo":
                self._set(at=live.at + 1)  # the photos one after another, then what they show together
                continue
            if rep.result == "failed":
                key = (step.shelf, "shelf") if step.shelf else (_same(step), rep.reason)  # each try pushes the shelf about
                failed[key] += 1
                if live.items and step.item and _retryable(rep.reason) and failed[key] >= todo.TRIES:  # on to the next
                    rest = [s for s in live.steps[live.at + 1:] if s.item != step.item]
                    self._set(items=todo.given_up(self.live.items, step.item, rep), steps=[*self.live.steps[:live.at + 1], *rest], at=live.at + 1)
                    continue
                if failed[key] >= (SHELF_TRIES.get(rep.reason, 2) if step.shelf else _tries(rep.reason)):  # what it tries in between does not help: say so, not round and round
                    return self._end("failed", rep.reason or "robot_error")
            think = live.find_out and step.do != "home" and (after is None or step.do != "wait" and after.do not in OBSERVES)  # nothing new before a look
            if rep.result in ("failed", "unsure") or rep.new or think:
                if not self._decide(reports):
                    return
                continue
            self._set(at=live.at + 1)

    def _prompt(self, live: P.AssistantLive, reports: list, heard: list, ctx: dict) -> tuple[str, str]:
        """What the decision model is given: how things stand, and with `heard` what was said."""
        system = DECIDE.format(language=LANGUAGES.get(self.lang, "English"), terms=TERMS.get(self.lang, TERMS["en"]),
                               advice="\n".join(f"- {g}: {a}" for g, a in _advice()), **_lines(ctx))
        system += self._remembered()
        situation = self._situation(live, reports, heard, ctx)
        if live.items or heard:
            system += todo.told(live.items, live.goal)
        if live.find_out:
            system += FIND_DECIDE.format(find_out=live.find_out, known=live.known or "none yet")
            tried = Counter(s.do for s, _ in reports if s.do not in ("goto", "home"))
            situation += "\nDone so far in this task: " + (", ".join(f"{do} {n} times" if n > 1 else do for do, n in tried.items()) or "nothing yet")
        return system + NOW.format(**_now(ctx)), situation

    def _decide(self, reports: list, said: bool = False, closing: bool = False) -> bool:
        """Ask the decision model what now, and change the plan; False when the plan has ended."""
        while True:  # one at a time: a sentence being thought over first (_consider)
            self._thought_over()
            with self._lock:
                if not self._talking or self._stopped():
                    self.live = self.live.model_copy(update={"phase": "thinking"})
                    break
        live = self.live
        assert live is not None
        if live.asks >= self._most(live)[1]:
            self._end("failed", "max_asks")
            return False
        heard = []
        with self._lock:
            heard, self._said = list(self._said), []
        self._set(phase="thinking", asks=live.asks + 1)
        ctx = self._told(live.chat)
        system, situation = self._prompt(live, reports, heard, ctx)
        if closing:
            situation += todo.CLOSING
        last = bool(live.find_out) and live.asks >= FIND_ASKS
        if last:
            situation += FIND_LAST
        try:
            try:
                ready, self._ready = self._ready, None
                answer = ready[2] if ready is not None and ready[:2] == (live.at, heard) else self.models.ask("decide", system, situation)
            except (ModelFailed, OSError):  # once more: it is out in the building with this
                if self._stopped():
                    raise
                answer = self.models.ask("decide", system, situation)
            for _ in range(PUSHES if live.find_out and not heard and not last else 0):
                ways = _untried(answer, reports, ctx)
                if not ways and not _too_far_to_read(answer, reports, ctx):
                    break
                self._set(asks=self.live.asks + 1)
                answer = self.models.ask("decide", system, situation + (
                    FIND_ON.format(find_out=live.find_out, ways="; ".join(ways)) if ways else FIND_SURE))
            if live.items and (left := self._left_out(live, answer, reports, ctx)):
                self._set(asks=self.live.asks + 1)
                answer = self.models.ask("decide", system, situation + todo.OPEN.format(open="; ".join(left)))
            if closed := closing and not heard and all(i.state != "todo" for i in live.items):
                if any(s.do != "home" for s in checked(answer, ctx, self._most(live)[0]).steps):  # it would begin again
                    self._set(asks=self.live.asks + 1)
                    answer = self.models.ask("decide", system, situation + todo.CLOSED)
            if (wrong := checked(answer, ctx, self._most(live)[0])).problem:
                answer = self.models.ask("decide", system, situation + UNUSABLE.format(why=wrong.detail or wrong.problem))
        except (ModelFailed, OSError, ValueError):
            self._end("failed", "model_failed")
            return False
        if self._stopped():
            self._end("stopped", self._stop_why)
            return False
        if self._said:  # something was said while it thought: decided once, with that
            with self._lock:
                self._said[:0] = heard
            return True
        plan = checked(answer, ctx, self._most(live)[0])
        if self._unstarted and not plan.problem and all(s.do == "home" for s in plan.steps):
            plan = plan.model_copy(update={"steps": []})  # nobody pressed Start, so it has not gone anywhere to come home from
        cut = _cut(live)
        try:
            finished = bool(json.loads(answer).get("done"))
            items = todo.changed(live.items, answer, reports, live.goal) if live.items or heard else []
            if (items or heard) and not finished and json.loads(answer).get("same") is True:
                again = [live.steps[cut - 1].model_copy(update={"status": "todo", "reason": "", "note": ""})] if heard and reports and reports[-1][1].reason == "interrupted" else []
                plan = plan.model_copy(update={"steps": [*again, *live.steps[cut:]]})  # what stopped only to hear it goes on
            if heard and self._holding:  # an answer to a question only: it stands on
                self._holding = json.loads(answer).get("same") is True and json.loads(answer).get("go_on") is not True
            if live.find_out:
                self._set(known=str(json.loads(answer).get("known") or live.known)[:1500])
        except (ValueError, AttributeError):
            finished, items, self._holding = False, live.items, False
        if items and not live.items:  # one thing became two
            plan = plan.model_copy(update={"steps": [s if s.item else s.model_copy(update={"item": 1}) for s in plan.steps]})
        if finished and any(s.item in todo.without_step(items, plan.steps) for s in live.steps[cut:]):
            plan, finished = plan.model_copy(update={"steps": live.steps[cut:], "reply": ""}), False  # told twice and still leaving things out
        if plan.problem == "model_failed" or plan.problem == "bad_answer":
            self._end("failed", "bad_answer")
            return False
        if live.find_out and not heard and not last and _untried(answer, reports, ctx) and (more := self._by_rule(live, reports, ctx)):
            plan, finished = plan.model_copy(update={"steps": more, "reply": ""}), False  # it gives up twice told: by the rules, then
        if live.find_out and not heard and not last and _went_near_and_did_not_look(answer, reports):  # what it read was read from afar
            home = [s for s in plan.steps if s.do == "home"][:1]
            plan, finished = plan.model_copy(update={"steps": [P.AssistantStep(do="look", question=live.find_out), *home], "reply": ""}), False
        if plan.steps and (bad := self.cannot(plan.steps)):  # said as it is, and the plan ends: never "I will" and then not
            self._say(bad.said(self.lang))
            self._end("failed", bad.why)
            return False
        if closed:
            again = any(s.do != "home" for s in plan.steps)
            home = [] if any(s.do == "home" and s.status == "ok" for s in live.steps[-1:]) else [s for s in plan.steps if s.do == "home"][:1]
            plan = plan.model_copy(update={"steps": home, "reply": todo.told_plainly(live.items) if again else plan.reply})
            items, finished = live.items, not home
        step, rep = reports[-1] if reports else (None, None)  # a thing found is shown with what is said about it
        told = self._one_look and not heard and len(reports) == 1 and rep.result == "ok" and all(s.do == "home" for s in plan.steps)
        self._one_look = False
        self._say("" if told else plan.reply, photo=f"{live.task}/{rep.photo}" if step and step.do == "find" and rep.photo else None)
        live = self.live
        assert live is not None
        if items:
            self._set(items=todo.settled(items, [] if finished else plan.steps, reports, decided=True), find_out="", change="")
            live = self.live
        self._due = ""
        if last or (finished and (live.find_out or live.items)):  # whatever else it would do; it still goes home when it says so
            plan = plan.model_copy(update={"steps": [s for s in plan.steps if s.do == "home"][:1]})
            finished = not plan.steps
        if finished or not plan.steps:
            self._set(steps=live.steps[:cut], at=cut, phase="step")
            self._end("done", "")
            return False
        new = self._new_steps(plan.steps, live.steps[cut:], items)
        if self._unstarted:
            new = self._in_place(new)
        ask = next((i for i, s in enumerate(new) if s.do == "ask"), None)
        if ask is not None and self._needs_start(new) and not self._needs_start(new[:ask]):
            new = new[:ask + 1]  # a question first: what follows depends on the answer, and is decided with it
        self._set(steps=[*live.steps[:cut], *new], at=cut, phase="step")
        return self._wait_start(plan.reply) if self._needs_start(new) else True

    def _new_steps(self, new: list[P.AssistantStep], planned: list[P.AssistantStep], items: list[P.AssistantItem]) -> list[P.AssistantStep]:
        """Steps from the decision model: a small move the plan did not have is marked as its own."""
        new = todo.numbered(new, items)
        had = [_step_json(s) for s in planned if not s.own]
        return [s if s.do not in ROAMS or _step_json(s) in had else s.model_copy(update={"own": True}) for s in new]

    def _left_out(self, live: P.AssistantLive, answer: str, reports: list, ctx: dict) -> list[str]:
        """What on the list an answer forgets: no result, and no step for it."""
        try:
            doc = json.loads(answer)
            plan = checked(answer, ctx, self._most(live)[0])
            items = todo.changed(live.items, answer, reports, live.goal)
        except (ValueError, AttributeError):
            return []
        if plan.problem:
            return []
        ahead = [] if doc.get("done") else live.steps[_cut(live):] if doc.get("same") is True else plan.steps
        items = todo.settled(items, ahead, reports, decided=not doc.get("done"))
        before = [] if doc.get("done") else todo.without_step(live.items, live.steps[_cut(live):])  # its steps never had a number
        return [f"{n}. {items[n - 1].what}" for n in todo.without_step(items, ahead) if n not in before]

    def _needs_start(self, new: list[P.AssistantStep]) -> bool:
        return self._big(new) or (self._unstarted and any(
            not _free(s) and s.do != "ask" and _key(s) not in self._approved_keys for s in new))

    def _big(self, new: list[P.AssistantStep]) -> bool:
        """A place, route or shelf move the plan did not have, or steps it did not have that make it clearly longer
        (more than 10 minutes, or more than half the time planned); trying a step again or waiting is not."""
        added = [s for s in new if _key(s) not in self._approved_keys]
        if any(s.do in BIG or s.do == "order_delete" or (s.do == "order" and not s.once) for s in added):
            return True
        extra = _estimate([s for s in added if s.do != "ask"])  # it waits for the person, not they for it
        if self.live is not None and self.live.find_out:
            return extra > 600  # finding it out is what they started
        return extra > 600 or (extra > 60 and extra > 0.5 * self._planned_s)

    def _hold(self, reports: list) -> bool:
        """Somebody said to wait: stand still, for as long as it takes, until they say to go on (then on with the step it was at) or say
        something else (the model decides with that). False when the plan has ended."""
        with self._lock:
            first = not self._holding
            rest = [s for s in self._said if not holding.is_wait(s[1])]  # said before it, not dealt with yet
            self._said.clear()
            self._holding = True
        words = holding.SAID.get(self.lang, holding.SAID["en"])
        self._set(phase="held", change="", until=None)
        if first:
            self._say(words["holds"])
        while not self._stopped():
            self._wake.wait(1.0)
            self._wake.clear()
            if self._alarmed():
                if not self._see_to():
                    return False
                if self.lookout.told_on:  # that is for the whole task
                    self._said.append(("", "go on"))
            with self._lock:
                said, self._said = list(self._said), []
                if said and holding.is_go_on(said[-1][1]):
                    self._holding, self._said = False, [*rest, *said[:-1]]
                elif any(not holding.is_wait(t) for _, t in said):
                    self._said = [*rest, *said]
                else:
                    continue
            self._set(phase="step")
            if self._holding or self._said:
                return True
            self._say(words["goes_on"])
            live = self.live
            if self._needs_start(live.steps[live.at:]):  # it had not been started yet
                self._due = self._due or live.goal
            if live.at < len(live.steps) and live.steps[live.at].status in ("ok", "unsure", "failed") and self._decides:
                return self._decide(reports)  # that step was over, and was being thought about
            return True
        self._end("stopped", self._stop_why)
        return False

    def _wait_start(self, why: str) -> bool:
        """Wait for Start, as long as for an answer: the robot stands somewhere on the way meanwhile, and what is
        planned (a patrol, the sentry) waits for it."""
        until, ahead = time.time() + self.limits.answer_s, self.live.steps[self.live.at:]
        self._set(phase="waiting_start", change=why or "the plan changed", until=until, hands_off=_hands_off(ahead))
        if not self._by_itself(self._page, ahead) or self.go is None or not self.go(self._page):
            self._tell_waiting(why)
        while not self._stopped():
            self._wake.wait(min(1.0, max(until - time.time(), 0.05)))
            self._wake.clear()
            if self._approved:
                with self._lock:
                    self._agreed()
                return True
            if self._said:  # something said instead of Start: think again with it
                self._set(phase="step", change="", until=None)
                return True
            if self._alarmed():
                if not self._see_to():
                    return False
                until = time.time() + self.limits.answer_s
                self._set(until=until)
            if time.time() >= until:
                self._end("stopped", "no_start")
                return False
        self._end("stopped", self._stop_why)
        return False

    def _agreed(self) -> None:
        """With the lock held: somebody pressed Start for the plan as it is now."""
        live = self.live
        self._approved, self._unstarted, self._due = False, self._unstarted and live.hands_off, ""
        self._approved_keys |= {_key(s) for s in live.steps}
        self._planned_s = _estimate(live.steps)
        self.live = live.model_copy(update={"phase": "step", "change": "", "until": None})

    def ask_person(self, step: P.AssistantStep, stopped: Callable[[], bool]) -> tuple[str, str, bool] | None:
        """Ask whoever watches (an "ask" step): (choice, who, timed out), or None when the plan was stopped or
        something else was said instead."""
        q = P.AssistantQuestion(id=uuid.uuid4().hex[:8], text=step.question or "", options=step.options[:4],
                                default=step.default, until=time.time() + self.limits.answer_s)
        with self._lock:
            self._answer = None
        self._set(phase="asking", question=q)
        self._tell_waiting(q.text)
        try:
            while time.time() < q.until:
                if stopped():
                    return None
                self._wake.wait(0.5)
                self._wake.clear()
                with self._lock:
                    got, self._answer = self._answer, None
                if got is not None:
                    return got[0], got[1], False
            return step.default, "", True
        finally:
            self._set(phase="step", question=None)

    def answer(self, qid: str, choice: str, by: str) -> str | None:
        with self._lock:
            live = self.live
            if live is None or live.question is None or live.question.id != qid:
                return "unknown_plan"
            self._answer = (choice[:200], by)
            self._turn("person", choice[:200], by=by)
        self._wake.set()
        return None

    def _mark(self, i: int, status: str, reason: str = "", note: str = "") -> None:
        with self._lock:
            live = self.live
            if live is not None and i < len(live.steps):
                steps = list(live.steps)
                steps[i] = steps[i].model_copy(update={"status": status, "reason": reason[:40], "note": note[:300]})
                self.live = live.model_copy(update={"steps": steps})

    def _end(self, state: str, why: str) -> None:
        with self._lock:
            live = self.live
            if live is None:
                return
            steps = [s.model_copy(update={"status": "skipped"}) if s.status == "todo" and state != "done" else s
                     for s in live.steps]
            if state == "stopped":  # no new words were acted on: the step ended for what ended the task
                steps = [s.model_copy(update={"reason": why}) if i == live.at and s.reason == "interrupted" else s for i, s in enumerate(steps)]
            self.live = live.model_copy(update={"state": state, "why": why, "phase": "step", "question": None,
                                                "change": "", "until": None, "steps": steps,
                                                "items": todo.over(live.items), "at": len(steps) if state == "done" else live.at})
            self._keep_card(state, why)

    def _by_rule(self, live: P.AssistantLive, reports: list[tuple[P.AssistantStep, P.StepReport]], ctx: dict) -> list[P.AssistantStep]:
        """What to do next in a task to find something out when the model would end it without the answer: wait and try the way again
        when the robot never got there, else look round, else wait, move a little and look round again. [] when that was all done."""
        done, dos = Counter(s.do for s, _ in reports), ctx.get("dos", ())
        look = P.AssistantStep(do="look_around", question=live.find_out)
        home = [P.AssistantStep(do="home")] if "home" in dos else []
        went = [(s, r) for s, r in reports if s.do == "goto"]
        if "look_around" not in dos or "wait" not in dos:
            return []
        if went and went[-1][1].result == "failed" and _retryable(went[-1][1].reason):
            if len(went) >= WAY_TRIES:
                return []
            again = went[-1][0].model_copy(update={"status": "todo", "reason": "", "note": ""})
            return [P.AssistantStep(do="wait", seconds=30.0 * len(went)), again, look, *home]
        if not done["look_around"]:
            return [look, *home]
        if done["look_around"] == 1 and "move" in dos:
            return [P.AssistantStep(do="wait", seconds=20.0), P.AssistantStep(do="move", meters=0.5, own=True), look, *home]
        return []

    def _situation(self, live: P.AssistantLive, reports: list, heard: list, ctx: dict) -> str:
        """What the decision model is told: the task, the plan so far, how the steps went, what is new."""
        before = self._said_before(live.chat, self._goal_line, GOAL_HISTORY)[0] if live.chat and self._goal_line else ""
        lines = [*([f"[Said before this task, the oldest first; it is over, and only tells what they mean:\n{before}]"] if before else []),
                 f"The person asked: {live.goal}", "The plan so far:"]
        for i, s in enumerate(live.steps):
            lines.append(f"{i + 1}. [{s.status}] {_step_json(s)}" + (f" ({s.reason or s.note})" if s.reason or s.note else ""))
        photos = next((n for n, (s, _) in enumerate(reversed(reports)) if s.do != "see_photo"), len(reports))
        full = max(REPORTS_IN_FULL, photos)  # photos looked at together are told together
        early, recent = reports[:-full], reports[-full:]
        if early:
            lines.append("Earlier steps: " + "; ".join(f"{s.do} {r.result}" for s, r in early))
        lines.append("How the latest steps went:")
        newest = next((r for s, r in reversed(reports) if s.do in ("look", "look_around")), None)
        for s, r in recent:
            old = {"seen": "before the newest look: it may look different now"} if s.do in ("look", "look_around") and r is not newest else {}
            lines.append(json.dumps({"step": s.do, **old, **r.model_dump(exclude={"photo", "robot"}, exclude_defaults=True)},
                                    ensure_ascii=False))
        if newest is not None and sum(s.do in ("look", "look_around") for s, _ in reports) > 1:
            lines.append("What is there now is what the newest look shows: put nothing in the answer that only an earlier one had, unless they ask to compare.")
        if reports and not heard and reports[-1][0].do == "see_photo":
            lines.append("They asked about what was seen already: say in \"reply\" what they asked for itself (the number, yes or no, which), by place when there "
                         "were several, never only that you looked; the same thing may be in two photos of one place. Answer from what the photos show, also when none of them shows it "
                         "(say so, and that you can go and look if they want). Drive nowhere for it, unless they asked for something that depends on it.")
        since = [s.do for s, r in reversed(reports)]
        looked = next((i for i, do in enumerate(since) if do in ("look", "look_around")), None)
        if looked and set(since[:looked]) & {"move", "turn", "goto", "approach", "other_side", "go_back"}:
            lines.append("The robot has moved since its last look and has not looked again: that answer was given already, and is not how it is from here. "
                         "Do not give it again; look again when they want to know.")
        if heard and (during := self._said_during(live, len(heard))):
            lines.append(f"[Said since this task began, the oldest first; it is dealt with:\n{during}]")
        for who, text in heard:
            lines.append(f"While it ran, {who or 'the person'} said: {text}")
        if heard:
            lines.append(HEARD)
            if self._holding:
                lines.append('[The robot stands still because they told it to wait. When what they say now only asks something, answer it in "reply" with '
                             '"same": true: it stands on. "go_on": true when they mean that it may go on.]')
        return "\n".join(lines)

    def _said_during(self, live: P.AssistantLive, new: int) -> str:
        """The lines of this task so far but for the last `new` sentences: "a bit more" is of what was asked before it."""
        c = self.chats.get(live.chat) if live.chat else None
        turns = [t for t in c.turns if t.id > self._goal_line] if c is not None else []
        last = {t.id for t in [t for t in turns if t.who == "person"][-new:]}
        return C.for_model([t for t in turns if t.id not in last], chars=GOAL_HISTORY)

    def _prune_photos(self) -> None:
        self.chats.prune()
        if not self.photos.exists():
            return
        shown = self.chats.tasks()
        cut = time.time() - PHOTOS_KEEP_DAYS * 86400
        for d in self.photos.iterdir():
            if d.is_dir() and d.name not in shown and d.stat().st_mtime < cut:
                shutil.rmtree(d, ignore_errors=True)


def _untried(answer: str, reports: list[tuple[P.AssistantStep, P.StepReport]], ctx: dict) -> list[str]:
    """What has not been tried yet when a model would end a task to find something out without its answer; empty when it goes on,
    has the answer from something that was seen, or tried it all."""
    try:
        doc = json.loads(answer)
        going_on = [s for s in doc.get("steps") or [] if s.get("do") != "home"]
        shown = any(s.do in SHOWS and r.result == "ok" for s, r in reports)
        if (going_on and not doc.get("done")) or (doc.get("answered") is True and shown):
            return []
    except (ValueError, AttributeError):
        return []
    done = {s.do for s, _ in reports}
    return [text for do, text in WAYS.items() if do in ctx.get("dos", ()) and do not in done]


def _too_far_to_read(answer: str, reports: list[tuple[P.AssistantStep, P.StepReport]], ctx: dict) -> bool:
    """An answer about something small with no look from close by. Asked from across a room to read a number, the vision model
    gave a wrong one and was sure of it (2026-12-23)."""
    try:
        doc = json.loads(answer)
        ends = doc.get("done") is True or all(s.get("do") == "home" for s in doc.get("steps") or [])
        small = doc.get("small") is not False and doc.get("answered") is True and ends  # a weak model leaves it out
    except (ValueError, AttributeError):
        return False
    tries = [rep.result for s, rep in reports if s.do == "approach"]  # one may have failed before the thing was seen at all
    return small and "approach" in ctx.get("dos", ()) and "ok" not in tries and len(tries) < 2


def _went_near_and_did_not_look(answer: str, reports: list[tuple[P.AssistantStep, P.StepReport]]) -> bool:
    """It would answer now, and the last thing it did was to go up to it: from there it has not looked yet."""
    try:
        doc = json.loads(answer)
        ends = doc.get("answered") is True and (doc.get("done") is True or all(s.get("do") == "home" for s in doc.get("steps") or []))
    except (ValueError, AttributeError):
        return False
    return ends and bool(reports) and reports[-1][0].do == "approach" and reports[-1][1].result == "ok"


def _cut(live: P.AssistantLive) -> int:
    """Where what a model gives begins: the step just run (or interrupted) stays as it went."""
    return live.at + 1 if live.at < len(live.steps) and live.steps[live.at].status != "todo" else live.at


def _advice():
    from .actions import ADVICE  # noqa: PLC0415  actions imports this module's LANGUAGES
    return ADVICE.items()


def _retryable(reason: str | None) -> bool:
    from .actions import REASONS  # noqa: PLC0415
    return REASONS.get(reason or "") == "way"


def _tries(reason: str | None) -> int:
    """How often the same step may fail for the same reason before the plan ends: a way may clear, the robot being on its
    dock or not able to do it does not change by asking again."""
    from .actions import REASONS  # noqa: PLC0415
    return 2 if REASONS.get(reason or "") in ("safety", "cannot") else 4


def _reads() -> set[str]:
    from .actions import AT_ONCE  # noqa: PLC0415
    return AT_ONCE


def _by_hand(steps: list[P.AssistantStep]) -> bool:
    """Something in it goes on when nobody is there: only the Start button starts it."""
    return any(s.do in ("order", "order_delete", "sentry", "guard") for s in steps)


def _hands_off(steps: list[P.AssistantStep]) -> bool:
    from .actions import hands_off  # noqa: PLC0415
    return all(hands_off(s) for s in steps)


def _stays(steps: list[P.AssistantStep]) -> list[P.AssistantStep]:
    """On its dock and going nowhere: no "back to the dock" at the end of it, which nobody asked for."""
    from .actions import hands_off  # noqa: PLC0415
    rest = [s for s in steps if s.do != "home"]
    return rest if rest and all(hands_off(s) or s.do in ("look", "photo", "speak", "lights") for s in rest) else steps


def _meant(answer: str, kept: list[P.AssistantMemory]) -> list[str]:
    """The ids of what a model says is to be forgotten."""
    try:
        given = json.loads(answer).get("forget")
    except (ValueError, AttributeError):  # asked again since
        return []
    return [kept[i - 1].id for i in dict.fromkeys(given) if type(i) is int and 0 < i <= len(kept)] if isinstance(given, list) else []


def _free(s: P.AssistantStep) -> bool:
    """Runs without Start: it only reads something, or looks from where the robot stands without its light."""
    return s.do in _reads() or (s.do == "look" and s.lamp is False)


def _bits(text: str) -> set[str]:
    """What names are compared by: words of three letters or more, and every two characters of Chinese or Japanese side by side."""
    runs = re.findall(r"[\u3040-\u30ff\u3400-\u9fff]+", text)
    return {w.casefold() for w in re.findall(r"[^\W\d_\u3040-\u30ff\u3400-\u9fff]{3,}", text)} | {r[i:i + 2] for r in runs for i in range(len(r) - 1)}


def _modes() -> set[str]:
    from .actions import MODES  # noqa: PLC0415
    return MODES


def _now(ctx: dict) -> dict:
    far, spots = ctx.get("far", {}), ctx.get("shelf_spots") if ctx.get("shelves") else None
    return {"time": ctx.get("time") or datetime.now().strftime("%Y-%m-%d (%A) %H:%M"), "now": ctx.get("now", "unknown"),
            "far": ", ".join(f"{n} {far[i]:.1f} m" + (" (no shelf can be set down there)" if spots and n not in spots else "")
                             for i, n, _ in ctx.get("places", []) if i in far) or "unknown"}


def _lines(ctx: dict) -> dict:
    facts = ctx.get("facts", {})
    places = ", ".join(f"{i}: {n}" + (f" ({'; '.join(x for x in (note, facts.get(i)) if x)})" if note or facts.get(i) else "")
                       for i, n, note in ctx.get("places", [])) or "none"
    return {"robot": ctx.get("robot", ""), "actions": "\n".join(f"- {a}" for a in ctx.get("actions", [])),
            "places": places, "routes": ", ".join(f"{i}: {n}" for i, n in ctx.get("routes", [])) or "none",
            "shelves": (", ".join(f"{i}: {n}" for i, n in ctx.get("shelves", [])) or "none") + (
                f". The only places a shelf can be set down at: {', '.join(ctx['shelf_spots'])}" if ctx.get("shelves") and ctx.get("shelf_spots") else ""),
            "orders": "; ".join(f"{i}: {n}" for i, n in ctx.get("orders", [])) or "none"}


def said_when(at: float, now: float, words: dict) -> tuple[str, str]:
    """When a photo was taken and how long ago, as people say it."""
    then, today = datetime.fromtimestamp(at), datetime.fromtimestamp(now).date()
    day = words["days"][0] if then.date() == today else words["days"][1] if then.date() == today - timedelta(days=1) else f"{then:%m/%d}"
    h, m = divmod(int(max(now - at, 0) // 60), 60)
    both, hours, minutes = words["hm"]
    ago = words["now"] if not h and not m else (both if h and m else hours if h else minutes).format(h=h, m=m)
    return f"{day} {then:%H:%M}", ago


def _key(s: P.AssistantStep) -> tuple:
    """Steps the same for a big change: a wait is never new, a step again is the same step."""
    if s.do == "order" and s.when is not None:
        return "order", s.when.model_dump_json()
    if s.do == "look":
        return "look", "" if s.lamp is not False else "in place"  # one that may turn the light on is not the one without
    return ("wait", "") if s.do == "wait" and (s.seconds or 0) <= 120 else (s.do, s.place or s.route or s.shelf or "")


def _same(s: P.AssistantStep) -> str:
    """A step as the same thing tried again, however the question is put."""
    return json.dumps(s.model_dump(include={"do", "place", "route", "shelf", "degrees", "area", "meters", "what", "camera"}), sort_keys=True)


def _estimate(steps: list[P.AssistantStep]) -> float:
    return sum((s.seconds or 5.0) if s.do == "wait" else (1.0 + len(s.text or "") / 6) if s.do == "speak"
               else ESTIMATE.get(s.do, 5.0) for s in steps)


def _step_json(s: P.AssistantStep) -> str:
    return json.dumps(s.model_dump(exclude={"status", "reason", "note", "name", "shelf_name", "x", "y", "yaw", "own", "via_names", "shot"}, exclude_defaults=True),
                      ensure_ascii=False)


def checked(answer: str, ctx: dict, max_steps: int = 30) -> P.AssistantPlan:
    """A model's answer as a plan: only actions this robot has, with places, routes and shelves it has. Turned down,
    it keeps no reply: the reply told of the steps thrown away ("going to the meeting room")."""
    try:
        doc = json.loads(answer)
        reply, items = str(doc.get("reply", ""))[:500], todo.named(doc)
        raw = doc.get("steps") or []
        if not isinstance(raw, list):
            raise ValueError("steps is not a list")
    except (ValueError, AttributeError) as e:
        return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail=f"{e}: {answer[:200]}")
    dos = set(ctx.get("dos", ()))
    names = {"place": {i: n for i, n, _ in ctx.get("places", [])}, "route": dict(ctx.get("routes", [])),
             "shelf": dict(ctx.get("shelves", []))}
    own = set(ctx.get("robot_actions", ()))
    steps: list[P.AssistantStep] = []
    for item in raw[:max(max_steps, todo.STEPS_EACH * len(items))]:
        if isinstance(item, dict) and not (isinstance(item.get("item"), int) and 1 <= item["item"] <= 99):
            item = {k: v for k, v in item.items() if k != "item"}
        if isinstance(item, dict) and item.get("do") == "order" and "order" in dos:
            made = _order(item, ctx)
            if isinstance(made, P.AssistantPlan):
                return made
            steps.append(made)
            continue
        if isinstance(item, dict) and isinstance(item.get("options"), list):  # for asking a person only; a model puts ten of them to a look
            item = {**item, "options": item["options"][:4] if item.get("do") == "ask" else []}
        try:
            step = P.AssistantStep.model_validate({k: v for k, v in item.items()
                                                   if k in P.AssistantStep.model_fields and k not in ("status", "reason", "note", "own", "shot")})
        except (ValidationError, AttributeError) as e:
            return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail=f"{e}: {item!r}"[:300])
        if step.do == "point" or (dos and step.do not in dos):
            return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail=f"no action {step.do}")
        for key in ("place", "route", "shelf"):
            given = getattr(step, key)
            if given is None:
                continue
            found = given if given in names[key] else next(  # a model may give the name for the id
                (i for i, n in names[key].items() if n.casefold() == given.casefold()), None)
            if found is None and key == "place" and step.do in ("goto", "check_way"):  # "go to the shelf": where it stands
                found = next((ctx["shelf_at"].get(i) for i, n in names["shelf"].items() if given.casefold() in (i.casefold(), n.casefold())), None) \
                    if ctx.get("shelf_at") else None
            if found is None:
                return P.AssistantPlan(reply="", steps=[], problem="unknown_place", detail=f"no {key} {given!r}")
            step = step.model_copy(update={key: found, **({"shelf_name": names[key][found]} if key == "shelf" else {}),
                                           "name": step.name or names[key][found]})
        if step.do == "face" and step.degrees is not None and not step.what and not step.person:
            step = step.model_copy(update={"do": "turn"})  # "face 180 degrees"
        need = {"goto": "place", "patrol": "route", "move_shelf": "shelf", "return_shelf": "shelf",
                "deliver": "shelf", "guide": "place", "find": "what"}.get(step.do)
        if need and getattr(step, need) is None or (step.do in ("move_shelf", "deliver") and not step.place):
            return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail=f"{step.do} without {need}")
        if step.do in ("speak", "notify", "save_place", "incident") and not step.text or step.do in ("look", "ask") and not step.question:
            return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail=f"{step.do} without its text")
        if step.do == "see_photo":
            shots = ctx.get("photos", [])
            if not step.photo or step.photo > len(shots):
                return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail=f"there is no photo {step.photo}")
            step = step.model_copy(update={"shot": shots[step.photo - 1]})
        if step.do == "order_delete" and step.order not in dict(ctx.get("orders", [])):
            return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail=f"no order {step.order}")
        if step.do == "order_delete":
            step = step.model_copy(update={"name": dict(ctx["orders"])[step.order].split(" [at ", 1)[0].split(" [on seeing ", 1)[0][:200]})
        if step.do == "records" and step.about is None:
            return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail="records about nothing")
        if step.do == "turn" and step.degrees is None and not step.place:
            return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail="turn without degrees")
        if step.do == "volume" and step.level is None:
            return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail="volume without level")
        if step.via:
            ids = [v if v in names["place"] else next((i for i, n in names["place"].items() if n.casefold() == v.casefold()), None) for v in step.via]
            if None in ids:
                return P.AssistantPlan(reply="", steps=[], problem="unknown_place", detail=f"no place among {step.via!r}")
            step = step.model_copy(update={"via": ids, "via_names": [names["place"][i] for i in ids]} if step.do == "goto" else {"via": []})
        if step.do == "move" and not step.meters or step.do == "check_way" and not step.meters and not step.place:
            return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail=f"{step.do} without meters")
        if step.do in ("locate", "face", "approach", "other_side", "goto_thing", "explore") and not step.what and not step.person:
            return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail=f"{step.do} without what")
        if step.do == "robot" and step.action not in own:
            return P.AssistantPlan(reply="", steps=[], problem="bad_answer", detail=f"no robot action {step.action}")
        if step.do == "robot":
            step = step.model_copy(update={"name": step.action or ""})
        if step.do == "wait" and step.seconds is None:
            step = step.model_copy(update={"seconds": 5.0})
        if step.do == "ask" and not step.default:
            step = step.model_copy(update={"default": "go on with the plan"})
        if step.change:
            fitted = _change(step, names["place"])
            if isinstance(fitted, P.AssistantPlan):
                return fitted
            step = step.model_copy(update={"change": fitted})
        steps.append(step)
    return P.AssistantPlan(reply=reply, steps=_orders_first(_handed_over_last(steps)), recent=doc.get("recent") is True,
                           go=doc.get("go") is True, find_out="" if items else str(doc.get("find_out") or "")[:300], items=items,
                           remember=str(doc.get("remember") or "")[:200])


def _order(item: dict, ctx: dict) -> P.AssistantStep | P.AssistantPlan:
    """A standing order a model made, its steps checked as a plan's are."""
    given = item.get("then") or []
    inner = checked(json.dumps({"reply": "", "steps": given}), ctx, 10)
    if inner.problem:
        return inner
    then = inner.steps
    try:
        when = P.OrderWhen.model_validate({k: v for k, v in (item.get("when") or {}).items() if v is not None})
    except (ValidationError, AttributeError) as e:
        return P.AssistantPlan(reply="", steps=[], problem="bad_order", detail=f"{e}"[:300])
    if when.kind == "time" and any(s.do in ("look", "look_around", "find") for s in then):
        then = [s for s in then if s.do != "notify"]  # what it finds is told by itself, in words nobody can know now
    if why := orders.fits(when, then):
        return P.AssistantPlan(reply="", steps=[], problem="bad_order", detail=why)
    return P.AssistantStep(do="order", when=when, then=then, once=bool(item.get("once")))


def _change(step: P.AssistantStep, places: dict[str, str]) -> dict | P.AssistantPlan:
    """What a step changes about its mode for this time (modes.py), its places by id; or why it may not."""
    change, bad = modes.fit(step.do, step.change)
    if bad:
        return P.AssistantPlan(reply="", steps=[], problem="not_changeable", detail=f"{step.do}: {', '.join(map(str, bad))[:200]}")
    for a in change.get("areas", []):
        pid = a["place"] if a["place"] in places else next(
            (i for i, n in places.items() if n.casefold() == a["place"].casefold()), None)
        if pid is None:
            return P.AssistantPlan(reply="", steps=[], problem="unknown_place", detail=f"no place {a['place']!r}")
        a |= {"place": pid, "name": places[pid]}
    return change


def _orders_first(steps: list[P.AssistantStep]) -> list[P.AssistantStep]:
    """An order is kept before anything is driven: one for this round, kept after it, would come too late. One that
    follows a question stays after it."""
    if any(s.do == "ask" for s in steps):
        return steps
    return sorted(steps, key=lambda s: s.do not in ("order", "order_delete"))


def _handed_over_last(steps: list[P.AssistantStep]) -> list[P.AssistantStep]:
    """A sentry or guard that starts now has the robot from then on: whatever else the plan does comes before it. Going
    home after it is dropped: both go home by themselves."""
    now = [s for s in steps if s.do == "guard" or (s.do == "sentry" and not s.start)]
    if not now:
        return steps
    after = steps.index(now[0])
    return [s for i, s in enumerate(steps) if s not in now and not (i > after and s.do == "home")] + now[-1:]


def vetted(steps: list[P.AssistantStep], ctx: dict) -> list[P.AssistantStep] | str:
    """Steps an agent sent (AgentPlan), with each place's and route's name, or why they cannot run. Unlike a model's
    plan, a point on the map is allowed: an agent can know where to go without a saved place."""
    names = {"place": {i: n for i, n, _ in ctx.get("places", [])}, "route": dict(ctx.get("routes", []))}
    out = []
    for step in steps:
        key = "place" if step.do == "goto" else "route" if step.do == "patrol" else None
        if key is not None:
            given = getattr(step, key) or ""
            if given not in names[key]:
                return f"no {key} {given!r}"
            step = step.model_copy(update={"name": names[key][given]})
        if step.do in ("order", "order_delete"):
            return "standing orders are a person's to make and end"
        if step.do == "point" and (step.x is None or step.y is None):
            return "point without x and y"
        if step.do == "speak" and not step.text:
            return "speak without text"
        if step.do == "wait" and step.seconds is None:
            step = step.model_copy(update={"seconds": 5.0})
        out.append(step)
    return out


class PlaceNotes:
    """A line on each saved place (Settings › Places), given to the models: data/assistant/places.json."""

    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "assistant" / "places.json"
        self.lock = threading.Lock()

    def all(self) -> dict[str, str]:
        try:
            return {str(k): str(v) for k, v in json.loads(self.path.read_text()).items()}
        except (OSError, ValueError, AttributeError):
            return {}

    def save(self, notes: dict[str, str]) -> None:
        with self.lock:
            write_text(self.path, json.dumps({k: v.strip()[:200] for k, v in notes.items() if v.strip()}, ensure_ascii=False,
                                      indent=1))
