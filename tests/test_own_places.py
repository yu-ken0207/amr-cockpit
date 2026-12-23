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
        own = next(p for p in r.json()["places"] if p["name"] == "Door")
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


@pytest.mark.slow
def test_the_robots_own_places_are_renamed_moved_and_removed_here(tmp_path):
    robot, ck = cockpit(tmp_path)
    sent = []
    real = robot.move_to_location
    robot.move_to_location = lambda i: sent.append(i) or real(i)
    try:
        web = TestClient(create_app(ck), client=("127.0.0.1", 5000))
        was = next(p for p in robot.locations() if p.id == "printer")
        at = lambda i: next((p for p in web.get("/api/locations").json() if p["id"] == i), None)  # noqa: E731
        other = next(p for p in ck.places if p.id not in ("printer", "home"))
        assert web.put("/api/places/own/printer", json={"name": other.name}).json()["detail"] == "name_taken"
        assert web.put("/api/places/own/printer", json={"name": "Copier"}).status_code == 200
        assert at("printer")["name"] == "Copier" and not ck.own_places.by_point(ck.map_id, "printer")
        assert web.put("/api/places/own/printer", json={"x": -500, "y": 0}).json()["detail"] == "in_wall"
        x = next(was.x + d for d in (-1.0, 1.0, -0.6, 0.6) if ck.clear_at(was.x + d, was.y))
        assert web.put("/api/places/own/printer", json={"x": x, "y": was.y, "theta": 0.0}).status_code == 200
        assert (at("printer")["name"], at("printer")["x"]) == ("Copier", x)
        assert next(p for p in robot.locations() if p.id == "printer") == was  # the robot keeps what it had
        assert ck.move_shelf("cart", "printer").detail == "not_supported"  # it would go to the old spot
        assert ck.teleop.take("me")
        assert ck.assistant.do("me", step(do="goto", place="printer"), lambda: False, "20260101-000000").result == "ok"
        assert abs(robot.get("pose")[1][0] - x) < 0.3 and sent == []  # sent to the point, not to the robot's own id
        r = web.delete("/api/places/own/printer").json()
        assert at("printer") is None and [(p["id"], p["name"]) for p in r["removed"]] == [("printer", "Copier")]
        assert web.post("/api/places/own/printer/restore").status_code == 200 and at("printer")["x"] == x
        back = {"name": was.name, "x": was.x, "y": was.y, "theta": was.theta}
        assert web.put("/api/places/own/printer", json=back).status_code == 200 and ck.own_places.changes(ck.map_id) == {}
        home = next(iter(ck.shelves.values())).home
        assert web.delete(f"/api/places/own/{home}").json()["detail"] == "fixed" and web.delete("/api/places/own/home").status_code == 409
        assert web.put(f"/api/places/own/{home}", json={"name": "Shelf corner"}).status_code == 200
    finally:
        ck.close()
