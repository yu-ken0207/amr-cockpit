"""The Kachaka calls build with the installed kachaka-api (no robot needed).
2026-11-06: following the newest proto on GitHub gave DepartFromChargerCommand, which SDK 3.17.5 lacks."""
import json
import math
import pathlib
import threading
import time
from types import SimpleNamespace

import grpc
from kachaka_api.generated import kachaka_api_pb2 as pb2
from pytest import approx

from amr_cockpit.adapters import kachaka
from amr_cockpit.adapters.base import RobotAdapter

# Static transforms read from a Kachaka Pro on 2026-11-08 (child: parent, xyz, quaternion xyzw).
TF = pathlib.Path(__file__).parent / "fixtures" / "kachaka_static_tf.json"


def bare():
    """An adapter without its robot: the base's store and stop signal, but no connection and no calibration read."""
    r = kachaka.KachakaAdapter.__new__(kachaka.KachakaAdapter)
    RobotAdapter.__init__(r)
    return r


def test_depart_turns_on_manual_mode():
    calls = []

    class Stub:
        def SetManualControlEnabled(self, req, timeout):  # noqa: N802  gRPC naming
            calls.append(req.enable)
            return pb2.SetManualControlEnabledResponse(result=pb2.Result(success=True))

    r = bare()
    r.stub = Stub()
    assert r.depart_dock().ok and calls == [True]


def test_failed_command_reports_last_error_code():
    # Without a map, StartCommand says 0 and the real reason (10259) is in the last command result.
    class Stub:
        def StartCommand(self, req, timeout):  # noqa: N802
            assert req.command.WhichOneof("command") == "return_home_command"
            return pb2.StartCommandResponse(result=pb2.Result(success=False, error_code=0))

        def GetLastCommandResult(self, req, timeout):  # noqa: N802
            return pb2.GetLastCommandResultResponse(result=pb2.Result(success=False, error_code=10259))

    r = bare()
    r.stub = Stub()
    res = r.return_home()
    assert not res.ok and res.code == 10259


def test_commands_build():
    for name, fn in [("move_to_location_command", lambda a: a.move_to_location("L01")),
                     ("move_to_pose_command", lambda a: a.move_to_pose(1, 2, 0.5)),
                     ("speak_command", lambda a: a.speak("hi")),
                     ("move_shelf_command", lambda a: a.move_shelf("S01", "L01")),
                     ("return_shelf_command", lambda a: a.return_shelf("S01"))]:
        class Stub:
            def StartCommand(self, req, timeout):  # noqa: N802
                assert req.command.WhichOneof("command") == name
                return pb2.StartCommandResponse(result=pb2.Result(success=True))

        r = bare()
        r.stub = Stub()
        assert fn(r).ok


def test_error_text_placeholders_are_removed():
    assert kachaka._join("{action_name} has been interrupted ", "") == "has been interrupted"
    assert kachaka._join("標題", "說明") == "標題 說明"


def tf_stub(tree):
    class Stub:
        def GetStaticTransform(self, req, timeout):  # noqa: N802
            return pb2.GetStaticTransformResponse(transforms=[
                pb2.RosTransformStamped(header=pb2.RosHeader(frame_id=parent), child_frame_id=child,
                                        translation=pb2.Vector3(x=x, y=y, z=z),
                                        rotation=pb2.Quaternion(x=qx, y=qy, z=qz, w=qw))
                for child, (parent, (x, y, z), (qx, qy, qz, qw)) in tree.items()])
    return Stub()


def test_sensor_mounting_comes_from_the_robot():
    # On that robot the front camera sits 7.5 cm high and looks 2.1° down. The lidar sits at laser_link (15.6 cm
    # ahead, as odometry confirms) and points the way laser_frame does (93.15°).
    r = bare()
    r.stub = tf_stub(json.loads(TF.read_text()))
    r._read_mounting()
    front, back = r.cameras
    assert (front.x, front.y, front.z) == approx((0.2016, -0.0005, 0.0749), abs=1e-4)
    assert [math.degrees(a) for a in (front.yaw, front.pitch, front.roll)] == approx([-0.48, 2.12, 0.48], abs=0.01)
    assert (back.x, back.z, back.yaw, back.pitch) == approx((-0.14, 0.07, math.pi, 0.0), abs=1e-4)
    assert back.on_demand
    assert r.lidar.x == approx(0.156, abs=1e-4) and math.degrees(r.lidar.yaw) == approx(93.15, abs=0.01)
    # The blind sector turns with the lidar and stays behind the robot.
    assert math.degrees(r.lidar.see_left) == approx(130.15, abs=0.01)
    assert math.degrees(r.lidar.see_right) == approx(110.85, abs=0.01)


def test_built_in_mounting_matches_the_robot_and_covers_a_failed_read():
    r = bare()
    r.stub = tf_stub(json.loads(TF.read_text()))
    r._read_mounting()
    for read, built_in in zip(r.cameras, kachaka.KachakaAdapter.cameras):
        assert [read.x, read.y, read.z, read.yaw, read.pitch, read.roll] == approx(
            [built_in.x, built_in.y, built_in.z, built_in.yaw, built_in.pitch, built_in.roll], abs=2e-4)
    assert (r.lidar.x, r.lidar.yaw) == approx((kachaka.KachakaAdapter.lidar.x, kachaka.KachakaAdapter.lidar.yaw), abs=2e-4)

    class Offline:
        def GetStaticTransform(self, req, timeout):  # noqa: N802
            raise grpc.RpcError()

    r = bare()
    r.stub = Offline()
    r._read_mounting()
    assert r.cameras == kachaka.KachakaAdapter.cameras and r.lidar == kachaka.KachakaAdapter.lidar


def test_velocity_uses_the_measured_scale():
    # 2026-11-08: SetRobotVelocity's 1.0 is about 0.44 m/s and 1.73 rad/s in the open.
    sent = []

    class Stub:
        def SetRobotVelocity(self, req, timeout):  # noqa: N802
            sent.append((round(req.linear, 3), round(req.angular, 3)))
            return pb2.SetRobotVelocityResponse(result=pb2.Result(success=True))

    r = bare()
    r.stub = Stub()
    r.set_velocity(0.22, 0.865)
    assert sent == [(0.5, 0.5)]


class _RpcError(grpc.RpcError):
    def __init__(self, code):
        self._code = code

    def code(self):
        return self._code


def _stream_with(answers):
    """Run the adapter's read loop for one stream against canned answers; return the store afterwards."""
    import threading
    import time

    from amr_cockpit.adapters.base import StreamStore
    r = bare()
    r.store = StreamStore()
    seen = iter(answers)

    def rpc(req, timeout):
        a = next(seen, None)
        if a is None:
            threading.Event().wait()  # no more answers: wait like a robot with nothing new, for good
        if isinstance(a, Exception):
            raise a
        return a

    threading.Thread(target=r._stream, args=("pose", rpc, lambda resp: "value", None, None), daemon=True).start()
    time.sleep(0.3)
    return r.store


def test_a_wait_that_ends_with_nothing_new_is_not_a_link_error():
    # On the dock the robot ends a waiting read for pose or lidar with CANCELLED after about 2.7 s.
    store = _stream_with([pb2.GetRobotPoseResponse(), _RpcError(grpc.StatusCode.CANCELLED),
                          _RpcError(grpc.StatusCode.DEADLINE_EXCEEDED)])
    assert store.errors == {} and store.get("pose")[1] == "value"


def test_a_real_link_problem_is_reported():
    store = _stream_with([_RpcError(grpc.StatusCode.UNAVAILABLE)])
    assert store.errors == {"pose": "UNAVAILABLE"}


def test_the_lidar_is_never_forced_on_at_the_charger():
    # 2026-11-06: forcing it on at the charger for about 15 min ended in error 21004. A full battery is there too.
    import threading
    import time

    from amr_cockpit.adapters.base import StreamStore
    asked = []

    class Stub:
        def ActivateLaserScan(self, req, timeout):  # noqa: N802
            asked.append(r.get("status")[1]["power"])
            return pb2.ActivateLaserScanResponse()

    r = bare()
    r.stub, r.store = Stub(), StreamStore()
    r.store.put("status", {"power": "full", "command": None})
    r.store.watch("page", +1)
    threading.Thread(target=r._keep_laser_on, daemon=True).start()
    time.sleep(0.7)
    assert asked == []
    r.store.put("status", {"power": "discharging", "command": None})
    time.sleep(0.7)
    seen = list(asked)
    r.store.put("status", {"power": "charging", "command": None})  # and the loop calls nothing more
    assert seen and set(seen) == {"discharging"}


def _left_alone(**status):
    from amr_cockpit.adapters.base import StreamStore
    r = bare()
    r.store, r.rest_on_dock = StreamStore(), True
    r.store.put("status", {"power": "charging", "command": None, **status})
    return r


def test_sensors_rest_only_when_the_robot_is_left_alone_on_its_charger():
    assert _left_alone()._resting() and _left_alone(power="full")._resting()
    assert not _left_alone(power="discharging")._resting()
    assert not _left_alone(power="unknown")._resting()
    assert not _left_alone(command="move_to_location_command")._resting()
    for watcher in ("page", "front"):  # a patrol, the sentry or the guard (they add "page"); somebody looking at the front camera
        r = _left_alone()
        r.store.watch(watcher, +1)
        assert not r._resting()
    for watcher in ("tab", "back"):  # a page that is only open; the back camera by itself
        r = _left_alone()
        r.store.watch(watcher, +1)
        assert r._resting()
    r = _left_alone()
    r.rest_on_dock = False
    assert not r._resting()
    r = _left_alone()
    r.store.drop("status")  # not heard from the robot yet
    assert not r._resting()


def test_a_resting_stream_stops_reading_forgets_its_last_value_and_wakes_when_watched():
    import threading
    import time
    r = _left_alone()
    r.store.put("scan", "old")
    calls = []

    def rpc(req, timeout):
        calls.append(1)
        time.sleep(0.02)
        return pb2.GetRosLaserScanResponse()

    threading.Thread(target=r._stream, args=("scan", rpc, lambda resp: "new", None, None), daemon=True).start()
    time.sleep(0.3)
    assert calls == [] and r.store.get("scan") == (0.0, None)
    r.store.watch("page", +1)
    time.sleep(0.4)
    assert calls and r.store.get("scan")[1] == "new"
    r.store.watch("page", -1)
    time.sleep(0.3)
    n = len(calls)
    time.sleep(0.3)
    assert len(calls) == n and r.store.get("scan")[1] is None


def test_odometry_and_pose_keep_being_read_on_the_charger():
    assert not {"odom", "pose", "status"} & kachaka.RESTING


def test_the_depth_camera_is_read_once_the_robot_answers_though_it_did_not_at_start():
    class Offline:
        def GetStaticTransform(self, req, timeout):  # noqa: N802
            raise grpc.RpcError()

    r = bare()
    r._tree, r._depth = {}, None
    r.stub = Offline()
    r._read_mounting()
    assert r._tree == {}
    tree = json.loads(TF.read_text())
    tree["tof_camera"] = ["base_link", [0.2, 0.0, 0.04], [0.0, 0.0, 0.0, 1.0]]
    back = tf_stub(tree)
    back.GetTofCameraRosCameraInfo = lambda req, timeout: pb2.GetTofCameraRosCameraInfoResponse(
        camera_info=pb2.RosCameraInfo(width=160, height=120, K=[89.0, 0, 77.0, 0, 89.0, 58.0, 0, 0, 1], D=[0.0] * 5))
    r.stub = back
    d = r.depth_camera()
    assert d.intrinsics.width == 160 and d.t[2] == approx(0.04, abs=0.02) and r._tree


def test_the_front_light_waits_for_the_depth_camera_and_comes_back_after_it(monkeypatch):
    monkeypatch.setattr(kachaka, "TOF_LIGHT_S", 0.3)
    sent = []

    class Stub:
        def SetFrontTorchIntensity(self, req, timeout):  # noqa: N802
            sent.append((req.intensity, time.monotonic()))

    r = bare()
    r.stub = Stub()
    frame = SimpleNamespace(is_available=True, image=SimpleNamespace(width=1, height=1, data=b""))
    r._on_tof(frame)
    t0 = time.monotonic()
    r.set_light("front", 0)
    r.set_light("front", 255)
    assert [i for i, _ in sent] == [0, 255] and sent[0][1] - t0 < 0.1 and sent[1][1] - t0 > 0.25
    r._on_tof(frame)  # it puts the light out: it is lit again
    threading.Thread(target=r._keep_laser_on, daemon=True).start()
    time.sleep(1.3)
    r.closed.set()
    assert [i for i, _ in sent] == [0, 255, 255]


def test_the_chime_is_put_on_the_robot_once(monkeypatch):
    monkeypatch.setattr(kachaka, "CHIME_S", 0.01)
    sounds, played = [], []

    class Stub:
        def GetSoundList(self, req, timeout):  # noqa: N802
            return pb2.GetSoundListResponse(sounds=sounds)

        def AddSound(self, req, timeout):  # noqa: N802
            assert req.data[:4] == b"RIFF"
            sounds.append(pb2.Sound(id="s1", name=req.name))
            return pb2.AddSoundResponse(result=pb2.Result(success=True), sound_id="s1")

        def PlaySound(self, req, timeout):  # noqa: N802
            played.append(req.sound_id)
            return pb2.PlaySoundResponse(result=pb2.Result(success=True))

    r = bare()
    r.stub = Stub()
    assert r.do_action("chime", {"n": 2}).ok and r.do_action("chime", {}).ok
    assert played == ["s1"] * 3 and len(sounds) == 1


def test_at_rest_does_not_depend_on_who_looks_at_a_camera_only_on_what_the_robot_does():
    r = _left_alone()
    assert r.at_rest()
    for watcher in ("tab", "front", "back", "tof"):  # or a page showing it live would take the robot for awake, and never stop
        r.store.watch(watcher, +1)
    assert r.at_rest() and not r._resting()
    r.store.watch("page", +1)  # a patrol
    assert not r.at_rest()
    assert not _left_alone(command="undock_command").at_rest() and not _left_alone(power="discharging").at_rest()


def test_a_picture_taken_at_rest_wakes_the_camera_for_it_and_lets_it_rest_again():
    import threading
    import time
    r = _left_alone()
    r.closed = threading.Event()
    r.store.put("front", b"old")
    r.store.drop("front")
    assert r.store.last("front")[1] == b"old" and r.get("front")[1] is None

    def camera():
        while not r.closed.is_set():
            if not r._resting():
                r.store.put("front", b"new")
            time.sleep(0.02)

    threading.Thread(target=camera, daemon=True).start()
    assert r.fresh("front")[1] == b"new" and r._resting()
    r.closed.set()
    time.sleep(0.05)
    r.store.drop("front")
    assert r.fresh("front", wait=0.1)[1] is None  # none came: never the old one for a new one


def test_off_its_charger_they_rest_once_the_cockpit_says_nobody_uses_the_robot():
    r = _left_alone(power="discharging")
    assert not r._resting() and not r.waking()
    r.left_alone = lambda: True
    assert r._resting() and r.at_rest() and r.waking()
    r.store.watch("front", +1)  # somebody looks at the front camera
    assert not r._resting() and r.at_rest()
    r.store.watch("front", -1)
    for status in ({"power": "unknown", "command": None}, {"power": "discharging", "command": "move_forward_command"}):
        r.store.put("status", status)
        assert not r._resting()


def test_a_standing_robots_lidar_is_not_kept_turning_for_a_page_left_open():
    import threading
    import time
    asked = []
    r = _left_alone(power="discharging")
    r.stub = type("Stub", (), {"ActivateLaserScan": lambda self, req, timeout: asked.append(1)})()
    r.left_alone = lambda: True
    r.store.watch("tab", +1)
    threading.Thread(target=r._keep_laser_on, daemon=True).start()
    time.sleep(0.8)
    assert asked == []
    r.left_alone = lambda: False
    time.sleep(0.8)
    r.left_alone = lambda: True
    assert asked
