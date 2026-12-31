"""The morning message: what it says of a night, what it leaves out, and when it goes."""
import time

import pytest

from amr_cockpit import digest as D
from amr_cockpit import protocol as P
from amr_cockpit.patrol_settings import PatrolSettingsStore


def at(day, hhmm):
    return time.mktime((2026, 3, day, int(hhmm[:2]), int(hhmm[3:]), 0, 0, 0, -1))


class Night:
    def __init__(self, tmp_path, **messages):
        self.st = PatrolSettingsStore(tmp_path)
        self.st.update(P.PatrolSettingsUpdate(events=self.st.events(), messages=P.MessageSettings(**{"language": "zh-TW", "link": "http://robot:8960", **messages}),
                                              sentry=P.SentrySettings(scheduled=True)))
        self.sessions, self.runs, self.incidents, self.sent, self.out = [], [], [], [], False
        self.dir = tmp_path
        self.make()

    def make(self):
        self.d = D.Digest(self.dir, self.st, sessions=lambda t: [s for s in self.sessions if s.started >= t], runs=lambda t: [r for r in self.runs if r.started >= t],
                          incidents=lambda t: self.incidents, near=lambda m, x, y: f"{x:.0f} 號桌旁", why=lambda c: {"robot_unreachable": "機器人沒有回應"}.get(c, ""),
                          busy=lambda: self.out, judged=lambda: True, post=self.sent.append)

    def says(self):
        m = self.d.message(at(2, "07:00"), at(3, "07:00"))
        return m and (m["title"], m["description"].split("\n"))


def session(**over):
    walks = [P.SentryWalk(started=at(2, "22:00") + k * 1800, ended=at(2, "22:15") + k * 1800) for k in range(14)]
    return P.SentrySession(**{"id": "s1", "trigger": "schedule", "started": at(2, "22:00"), "until": at(3, "06:00"), "ended": at(3, "06:00"),
                              "outcome": "done", "walks": walks, **over})


def run(judged=("normal",) * 3, **over):
    stops = [P.PatrolRunStop(id=f"p{k}", name=n, x=0, y=0, note="", state="reached", photos=[f"{k}.jpg"]) for k, n in enumerate(("門口", "印表機", "會議室"))]
    notes = [P.PatrolAnnotation(target=f"p{k}", verdict=v, kind="stop", at=1) for k, v in enumerate(judged) if v]
    return P.PatrolRun(**{"id": "r1", "route": "r", "name": "早上巡檢", "trial": False, "trigger": "schedule", "started": at(3, "06:00"), "ended": at(3, "06:20"),
                          "outcome": "completed", "stops": stops, "annotations": notes, **over})


def test_a_quiet_night_is_one_short_message(tmp_path):
    n = Night(tmp_path)
    n.sessions, n.runs = [session()], [run()]
    assert n.says() == ("昨晚沒有異常", ["哨兵走了 14 趟。", "06:00 早上巡檢：3 個點都正常。"])


def test_what_was_told_is_listed_with_what_came_of_it(tmp_path):
    n = Night(tmp_path)
    n.sessions, n.runs = [session()], [run()]
    n.d.told("sentry", "s1", "e1", "印表機旁", "疑似冒煙或火光", at(3, "02:14"))
    assert n.says()[0] == "昨晚有 1 件事要看" and n.says()[1][0] == "02:14 印表機旁：疑似冒煙或火光，還沒有人確認"
    n.incidents = [P.Incident(id="i", kind="smoke_fire", source="sentry", ref="s1", target="e1", title="x", at=at(3, "02:14"), state="closed", outcome="false_alarm")]
    assert n.says()[0] == "昨晚有 1 件異常，都處理好了" and n.says()[1][0].endswith("是誤報")
    n.d.told("patrol", "r1", "p1", "印表機", "地上多了紙箱", at(3, "06:05"))  # a model said later that it was nothing
    assert len([x for x in n.says()[1] if "，" in x]) == 1


def test_what_was_not_looked_at_is_said_and_never_no_anomaly_alone(tmp_path):
    n = Night(tmp_path)
    assert n.says() == ("昨晚沒有發現異常，但有些地方沒看到", ["哨兵沒有出動。"])
    n.sessions = [session(unreachable=[(3.0, 1.0)])]
    r = run(judged=("normal", "unclear", None))
    r.stops[0].state = "skipped"
    n.runs = [r, run(id="r0", name="晚上巡檢", started=at(2, "22:00"), outcome="missed", reason=P.Note(code="robot_unreachable"), stops=[], annotations=[])]
    n.d.kept["blind"] = [[at(3, "02:10"), at(3, "03:20")]]
    title, lines = n.says()
    assert title == "昨晚沒有發現異常，但有些地方沒看到"
    text = "\n".join(lines)
    for said in ("02:10 到 03:20 模型沒有回應", "沒走到的位置：3 號桌旁", "3 個點到了 2 個", "沒到的點：門口", "看不清楚的點：印表機", "沒有判讀的點：會議室",
                 "22:00 晚上巡檢沒有出發：機器人沒有回應"):
        assert said in text, said


def test_changes_only_written_down_are_counted(tmp_path):
    n = Night(tmp_path)
    box = P.PatrolSeenThing(name="紙箱", what="new", box=(0.1, 0.1, 0.2, 0.2))
    seen = [P.PatrolSeen(id=str(k), stop="p1", camera="front", photo="a.jpg", ref_run="r0", ref_photo="a.jpg", at=1, things=[box], matters=False, note="", said=said)
            for k, said in enumerate((None, "normal"))]
    n.sessions, n.runs = [session()], [run(seen=seen, changes=[P.PatrolChange(id="c1", kind="gone", x=0, y=0, size=0.3)])]
    title, lines = n.says()
    assert title == "昨晚沒有異常" and lines[-1] == "另外記下 2 處變化，沒有通知。"


def test_it_goes_once_a_day_waits_for_a_patrol_and_catches_up_after_a_restart(tmp_path):
    n = Night(tmp_path)
    n.sessions, n.runs = [session()], [run()]
    n.d.tick(at(2, "12:00"))  # the first time it runs: from the last 07:00 on
    n.out = True
    n.d.tick(at(3, "07:00"))
    assert n.sent == []
    n.out = False
    n.d.told("sentry", "s1", "e1", "印表機旁", "冒煙", at(3, "02:14"))
    n.make()  # restarted: what was told is still known
    n.d.tick(at(3, "07:10"))
    n.d.tick(at(3, "07:11"))
    assert len(n.sent) == 1 and n.sent[0]["title"] == "昨晚有 1 件事要看" and n.sent[0]["url"] == "http://robot:8960/?records=1"
    n.d.tick(at(4, "12:00"))  # it was not running at 07:00: too late now, in the next one
    assert len(n.sent) == 1
    n.d.tick(at(5, "07:01"))
    assert len(n.sent) == 2


@pytest.mark.parametrize("digest", ["", "07:00"])
def test_with_nothing_to_go_out_or_switched_off_it_says_nothing(tmp_path, digest):
    n = Night(tmp_path, digest=digest)
    n.st.update(P.PatrolSettingsUpdate(events=n.st.events(), sentry=P.SentrySettings()))
    n.d.tick(at(2, "12:00"))
    n.d.tick(at(3, "07:01"))
    assert n.sent == []


def test_hours_without_a_model_are_kept_over_a_restart(tmp_path):
    n = Night(tmp_path)
    n.d.blind(True)
    n.d.blind(True)
    n.make()
    assert len(n.d.kept["blind"]) == 1 and n.d.kept["blind"][0][1] is None
    n.d.blind(False)
    assert n.d.kept["blind"][0][1] is not None


def test_what_is_told_while_a_message_is_made_goes_into_the_next_one_and_old_ones_go(tmp_path):
    n = Night(tmp_path)
    n.sessions = [session()]
    n.d.tick(at(2, "12:00"))
    n.d.told("sentry", "s1", "e1", "印表機旁", "冒煙", at(3, "02:14"))
    n.d.post = lambda m: n.sent.append(m)
    message = n.d.message
    n.d.message = lambda *a: (message(*a), n.d.told("sentry", "s1", "e2", "門口", "有人", at(3, "07:00")))[0]
    n.d.tick(at(3, "07:00"))
    assert len(n.sent) == 1 and [e["target"] for e in n.d.kept["told"]] == ["e2"]
    n.d.told("sentry", "s1", "e3", "門口", "有人", at(20, "07:00"))  # with the message off nothing else takes them out
    assert [e["target"] for e in n.d.kept["told"]] == ["e3"]
