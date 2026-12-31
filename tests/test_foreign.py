"""Someone else at the robot's controls (foreign.py): which commands and manual control are told, once each."""
from kachaka_api.generated import kachaka_api_pb2 as pb2

from amr_cockpit.adapters import kachaka
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.alerts import Alerts
from amr_cockpit.config import Config
from amr_cockpit.foreign import ForeignWatch
from amr_cockpit.patrol_settings import PatrolSettingsStore
from amr_cockpit.protocol import MessageSettings, PatrolSettingsUpdate
from amr_cockpit.server import Cockpit


class FakeChannels:
    def __init__(self):
        self.posts = []

    def post(self, mention, message, image=None):
        self.posts.append((mention, message, image))


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def watch():
    told, clock = [], Clock()
    return ForeignWatch(lambda kind, what: told.append((kind, what)), now=clock), told, clock


def test_what_runs_when_the_cockpit_starts_is_taken_as_its_own():
    w, told, clock = watch()
    w.look("c0", "move_to_pose_command", True)  # first look: nothing told
    clock.t += 10
    w.look("c0", "move_to_pose_command", True)
    assert told == []


def test_a_command_of_ours_is_not_told_but_another_one_is_told_once():
    w, told, clock = watch()
    w.look("", None, False)
    clock.t += 10
    w.starting()
    w.look("c1", "move_to_location_command", False)  # ours, before its id came back: within the grace
    w.issued("c1")
    clock.t += 10
    w.look("c1", "move_to_location_command", False)
    assert told == []
    w.look("x1", "return_home_command", False)
    w.look("x1", "return_home_command", False)
    assert told == [("command", "return_home_command")]


def test_an_unknown_command_seen_while_ours_is_starting_waits_for_the_grace_to_pass():
    w, told, clock = watch()
    w.look("", None, False)
    clock.t += 10
    w.starting()
    w.look("x1", "move_shelf_command", False)
    assert told == []
    clock.t += 5
    w.look("x1", "move_shelf_command", False)
    assert told == [("command", "move_shelf_command")]


def test_manual_control_is_told_unless_the_cockpit_took_it():
    w, told, clock = watch()
    w.look("", None, False)
    clock.t += 10
    w.driving()
    w.look("", None, True)  # the cockpit drives
    w.look("", None, False)
    clock.t += 10
    w.look("", None, True)  # nothing of ours behind it
    w.look("", None, True)  # still on: told once
    assert told == [("manual", None)]


def test_each_kind_is_told_at_most_once_a_minute():
    w, told, clock = watch()
    w.look("", None, False)
    clock.t += 10
    w.look("x1", "move_to_pose_command", False)
    clock.t += 5
    w.look("x2", "move_to_pose_command", False)  # a second command within the minute
    clock.t += 60
    w.look("x3", "move_forward_command", False)
    assert told == [("command", "move_to_pose_command"), ("command", "move_forward_command")]


def test_the_adapter_records_its_own_commands_and_driving():
    class Stub:
        def StartCommand(self, req, timeout):  # noqa: N802
            return pb2.StartCommandResponse(result=pb2.Result(success=True), command_id="c9")

        def SetRobotVelocity(self, req, timeout):  # noqa: N802
            return pb2.SetRobotVelocityResponse(result=pb2.Result(success=True))

    r = kachaka.KachakaAdapter.__new__(kachaka.KachakaAdapter)
    r.stub, r.foreign = Stub(), ForeignWatch()
    assert r.move_to_pose(1, 2, 0).ok
    r.set_velocity(0.1, 0)
    assert "c9" in r.foreign.ours and r.foreign.drove > float("-inf") and r.foreign.started > float("-inf")


def test_the_message_says_what_ran_and_where(tmp_path):
    st = PatrolSettingsStore(tmp_path)
    st.update(PatrolSettingsUpdate(events=st.events(), messages=MessageSettings(language="zh-TW")))
    d = FakeChannels()
    Alerts(st, d, lambda run, name: None).someone_else("command", "return_home_command", (1.25, -3.0, 0.0))
    mention, embed, _ = d.posts[0]
    assert mention and embed["title"] == "有人透過駕駛台以外的方式控制機器人"
    assert "「回充電座」" in embed["description"] and "地圖 (1.2, -3.0)" in embed["description"]
    assert "自行回充電座" in embed["description"]
    Alerts(st, d, lambda run, name: None).someone_else("manual", None, None)
    assert "手動操控" in d.posts[1][1]["description"] and "地圖" not in d.posts[1][1]["description"]


def test_the_cockpit_tells_only_when_the_setting_is_on(tmp_path):
    robot = MockAdapter()
    robot.foreign = ForeignWatch()
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok"), robot)
    d = FakeChannels()
    ck.alerts.channels = d
    assert robot.foreign.notify == ck._someone_else
    assert ck.patrol_settings.get().messages.foreign  # on unless switched off
    ck._someone_else("manual", None)
    assert len(d.posts) == 1
    ck.patrol_settings.update(PatrolSettingsUpdate(events=ck.patrol_settings.events(),
                                                     messages=MessageSettings(foreign=False)))
    assert not ck.patrol_settings.get().messages.foreign
    ck._someone_else("manual", None)
    assert len(d.posts) == 1


def test_a_start_the_robot_did_not_answer_but_runs_is_ours_and_a_stranger_after_it_is_still_told():
    # 2026-11-26 23:00: the sentry's "go to pose" timed out after 3 s, ran all the same, and was told as somebody
    # else's; the sentry made way for itself.
    w, told, clock = watch()
    w.look("", None, False)
    w.starting()
    clock.t += 3.5  # the start's 3 s went by with no answer: no id of ours came back
    w.unanswered()
    clock.t += 1.5
    w.look("that-one", "move_to_pose_command", False)
    assert told == []
    clock.t += 5.0
    w.look("a-stranger", "return_home_command", False)  # one start unanswered excuses one command, not the next
    assert told == [("command", "return_home_command")]


def test_the_robot_putting_itself_back_on_its_dock_is_nobody_else():
    # 2026-12-31 01:15: the charging contact dropped, and the robot went home by itself again and again.
    w, told, clock = watch()
    w.look("", None, False)
    w.starting()  # our way home
    clock.t += 30
    w.look("", None, False, True)
    for k in range(4):  # 100 s apart, not charging in between
        clock.t += 100
        w.look(f"own-{k}", "return_home_command", False, False)
    assert told == []
    clock.t += 5
    w.look("x1", "move_to_pose_command", False, False)  # anything else is somebody
    assert told == [("command", "move_to_pose_command")]


def test_a_return_home_after_we_drove_it_off_is_somebody_else():
    for off in ("starting", "driving"):
        w, told, clock = watch()
        w.look("", None, False, True)
        clock.t += 10
        getattr(w, off)()
        clock.t += 20
        w.look("x1", "return_home_command", False, False)
        assert told == [("command", "return_home_command")]


def test_a_return_home_long_after_it_charged_is_somebody_else():
    w, told, clock = watch()
    w.look("", None, False, True)
    clock.t += 200
    w.look("x1", "return_home_command", False, False)
    assert told == [("command", "return_home_command")]
