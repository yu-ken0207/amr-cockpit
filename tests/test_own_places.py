"""Places the cockpit keeps itself, on a robot whose own can only be read (own_places.py)."""
import pytest
from fastapi.testclient import TestClient

from amr_cockpit.server import create_app
from tests.test_modes import cockpit, step


@pytest.mark.slow
def test_a_place_of_the_cockpits_own_is_one_more_place_to_go(tmp_path):
    robot, ck = cockpit(tmp_path)
    sent = []
    real = robot.move_to_location
    robot.move_to_location = lambda i: sent.append(i) or real(i)
    try:
        web = TestClient(create_app(ck), client=("127.0.0.1", 5000))
        spot = next(p for p in ck.places if p.id == "printer")
        rev = ck.places_rev
        r = web.post("/api/places/own", json={"name": "Door", "x": spot.x, "y": spot.y, "theta": 1.0})
        assert r.status_code == 200, r.text
        own = next(p for p in r.json()["places"] if p["own"])
        assert own["name"] == "Door" and ck.places_rev == rev + 1 and own["id"] in {p["id"] for p in web.get("/api/locations").json()}
        for wrong, why in (({"name": "door"}, "name_taken"), ({"name": "Wall", "x": -500, "y": 0}, "in_wall")):
            r = web.post("/api/places/own", json=wrong)
            assert (r.status_code, r.json()["detail"]) == (409, why)
        assert own["id"] in [i for i, *_ in ck._assistant_context()["places"]]  # the assistant may go there
        assert own["id"] not in {p.id for p in ck.map_archive.places(ck.map_id) or []}  # not one the robot's app has to move
        assert ck.move_shelf("cart", own["id"]).detail == "not_supported"
        assert ck.teleop.take("me")
        rep = ck.assistant.do("me", step(do="goto", place=own["id"]), lambda: False, "20260101-000000")
        assert rep.result == "ok", rep
        x, y, yaw = robot.get("pose")[1]
        assert abs(x - spot.x) < 0.3 and abs(y - spot.y) < 0.3 and abs(yaw - 1.0) < 0.3 and sent == []
        assert web.delete(f"/api/places/own/{own['id']}").status_code == 200
        assert web.delete(f"/api/places/own/{own['id']}").status_code == 404 and ck._place(own["id"]) is None
    finally:
        ck.close()
