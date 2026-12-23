"""What cannot be done is known before it is promised (doable.py)."""
import pytest

from amr_cockpit import doable
from amr_cockpit import protocol as P
from tests.test_modes import cockpit


@pytest.mark.slow
def test_the_cockpits_own_rules_say_what_a_plan_cannot_do(tmp_path):
    robot, ck = cockpit(tmp_path)
    try:
        spot = next(p for p in ck.places if p.id == "printer")
        door = ck.own_places.add(ck.map_id, "Door", spot.x, spot.y, 0.0)
        ck.places = ck.read_places(ck.map_id)
        step = lambda do, **kw: P.AssistantStep(do=do, **kw)  # noqa: E731
        why = lambda *steps: getattr(doable.cannot(ck, list(steps)), "why", None)  # noqa: E731
        bad = doable.cannot(ck, [step("move_shelf", shelf="cart", place=door.id)])
        assert bad.why == "shelf_place" and "Printer" in bad.can and not {"Door", "Dock", "Cart's home"} & set(bad.can)
        assert why(step("deliver", shelf="cart", place=door.id)) == "shelf_place"
        assert why(step("move_shelf", shelf="cart", place="printer")) is None and why(step("goto", place=door.id)) is None
        assert why(step("move_shelf", shelf="cart", place="cart_home")) == "shelf_there"
        assert why(step("turn", degrees=90)) == "on_dock" and why(step("goto", place="printer"), step("turn", degrees=90)) is None
        assert why(step("goto", place="printer"), step("home"), step("turn", degrees=90)) == "on_dock"
        ck.zone_store.save(ck.map_id, [P.KeepOut(id="z", x1=spot.x - 1, y1=spot.y - 1, x2=spot.x + 1, y2=spot.y + 1)])
        assert why(step("goto", place="printer")) == "keep_out"
        assert "Printer" not in doable.cannot(ck, [step("move_shelf", shelf="cart", place=door.id)]).can
        later = P.OrderWhen(kind="time", times=["09:00"], days=[0])
        assert why(step("order", when=later, then=[step("goto", place="printer"), step("home")])) is None  # the zone may be gone by then
        facts = doable.facts(ck)
        assert "m from the robot" in facts["printer"] and "no shelf" in facts[door.id] and "no shelf" not in facts["printer"]
        assert "own spot of the shelf Cart" in facts["cart_home"]
    finally:
        ck.close()
