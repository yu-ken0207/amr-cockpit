"""Keep-out zone geometry and storage."""
import math

from amr_cockpit import zones
from amr_cockpit.adapters.kachaka import KachakaAdapter
from amr_cockpit.protocol import Zone

BODY = KachakaAdapter.body
Z = Zone(id="a", x1=1.0, y1=-0.5, x2=2.0, y2=0.5)


def test_normalized_orders_corners():
    z = zones.normalized(Zone(id="b", x1=2, y1=1, x2=0, y2=-1))
    assert (z.x1, z.y1, z.x2, z.y2) == (0, -1, 2, 1)


def test_boundary_points_in_robot_frame():
    pts = zones.boundary_points([Z], (0.0, 0.0, 0.0))
    assert len(pts) > 0 and pts[:, 0].min() >= 0.99  # nearest edge 1 m ahead
    turned = zones.boundary_points([Z], (0.0, 0.0, math.pi / 2))  # facing +y: the zone is on the right
    assert turned[:, 1].max() <= -0.99


def test_boundary_points_skip_far_and_containing_zones():
    assert len(zones.boundary_points([Z], (5.0, 5.0, 0.0))) == 0
    assert len(zones.boundary_points([Z], (1.5, 0.0, 0.0))) == 0


def test_clearance_is_the_gap_or_how_deep_the_body_reaches_in():
    assert math.isclose(zones.clearance(Z, (0.5, 0.0, 0.0), BODY), 1.0 - 0.737, abs_tol=1e-6)  # nose at 0.737
    assert math.isclose(zones.clearance(Z, (0.8, 0.0, 0.0), BODY), -0.037, abs_tol=1e-6)  # nose 1.037 inside
    tiny = Zone(id="t", x1=0.05, y1=-0.02, x2=0.1, y2=0.02)  # fully under the robot
    assert zones.clearance(tiny, (0.0, 0.0, 0.0), BODY) < 0


def test_store_round_trip(tmp_path):
    store = zones.ZoneStore(tmp_path)
    assert store.get("map 1") == []
    rev = store.save("map 1", [Zone(id="x", x1=3, y1=3, x2=1, y2=1)])
    assert rev == 1
    again = zones.ZoneStore(tmp_path)
    assert again.get("map 1")[0].x1 == 1
    assert again.get("other") == []
