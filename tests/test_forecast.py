"""Planning a capture for a reconstruction (capture-plans.md, step 3): the forecast before a run, and what a run's
photos come to after it."""
import tempfile
import time
from pathlib import Path

from amr_cockpit import capture as cap
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit


def cockpit(tmp: Path) -> Cockpit:
    ck = Cockpit(Config(data_dir=tmp, web_dir=tmp / "web"), MockAdapter())
    ck.start()
    deadline = time.time() + 5
    while (ck.map is None or ck.robot.get("pose")[1] is None) and time.time() < deadline:
        time.sleep(0.1)
    return ck


def test_more_turns_photograph_more_and_a_lonely_turn_is_told(tmp_path):
    ck = cockpit(tmp_path)
    area = P.CaptureArea(x1=0.5, y1=0.5, x2=7.5, y2=6.0)
    lay = ck.capture_layout(area)
    plan = P.CapturePlan(id="p", name="P", map_id="mock-office", area=area, path=lay.path, turns=lay.turns)
    full = ck.capture_forecast(plan)
    assert 0.4 < full.share <= 1.0 and full.good and not full.lonely
    few = ck.capture_forecast(plan.model_copy(update={"turns": plan.turns[::4], "path": []}))
    assert few.share < full.share
    alone = plan.model_copy(update={"path": [], "turns": [P.CaptureTurn(x=3.3, y=5.6), P.CaptureTurn(x=6.5, y=1.5)]})
    f = ck.capture_forecast(alone)
    assert len(f.lonely) == 2  # 4 m apart: nothing in common
    saved = ck.save_capture_plan(plan)
    ck.capture_forecast(saved)
    assert ck.stored_forecast("p", saved.version).share == full.share  # kept for the run's summary


def frame(t, cam="front", x=0.0, yaw=0.0, sharp=100.0, bright=80.0, masked=()):
    return {"t": t, "camera": cam, "x": x, "y": 0.0, "yaw": yaw, "sharp": sharp, "bright": bright, "masked": list(masked)}


def test_what_photos_a_reconstruction_would_take():
    frames = [frame(i, x=0.1 * i) for i in range(10)]
    frames += [frame(10, x=1.0, sharp=10.0), frame(11, x=1.1, bright=5.0), frame(12, x=1.2, masked=[(0, 0, 640, 720)]),
               frame(13, x=1.2), frame(14, x=1.21)]  # blurred, dark, half masked; standing still twice
    s = cap.summarize(frames, {"front": (1280, 720)})
    assert s.usable == 11 and abs(s.blurred - 1 / 15) < 1e-3 and abs(s.dark - 1 / 15) < 1e-3 and abs(s.masked - 1 / 15) < 1e-3
    assert cap.summarize([{k: v for k, v in f.items() if k != "bright"} for f in frames], {}).dark is None


def test_before_it_sets_off_it_says_what_may_spoil_it(tmp_path):
    ck = cockpit(tmp_path)
    plan = P.CapturePlan(id="p", name="P", map_id="mock-office", area=P.CaptureArea(x1=0.5, y1=0.5, x2=7.5, y2=6.0),
                         turns=[P.CaptureTurn(x=3.0, y=2.0), P.CaptureTurn(x=6.0, y=4.0)])
    ck.robot.people.append(__import__("amr_cockpit.adapters.mock_world", fromlist=["Person"]).Person(6.1, 4.0))
    time.sleep(0.5)  # the simulated lidar sees them now
    ck.robot.pose = [5.5, 4.0, 0.0]
    time.sleep(0.5)
    c = ck.capture_checks(ck.prepare_plan(plan))
    assert c.blocked == [(6.0, 4.0)] and not c.dark  # someone stands where it would turn; the office is lit
