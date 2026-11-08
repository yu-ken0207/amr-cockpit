"""The Kachaka calls build with the installed kachaka-api (no robot needed).
2026-11-06: following the newest proto on GitHub gave DepartFromChargerCommand, which SDK 3.17.5 lacks."""
from kachaka_api.generated import kachaka_api_pb2 as pb2

from amr_cockpit.adapters import kachaka


def bare():
    return kachaka.KachakaAdapter.__new__(kachaka.KachakaAdapter)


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
