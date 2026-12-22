"""--check-commands: sentences from the robot's places and routes, judged against the steps they should get."""
from types import SimpleNamespace

from amr_cockpit import command_check as C
from amr_cockpit import protocol as P

PLACES = [("L03", "Printer"), ("S01_home", "Shelf home")]
ROUTES = [("office", "Office round")]


class Planner:
    """Plans as a model might: right, except the meeting room becomes the shelf's home."""

    def plan(self, text, lang):
        step = P.AssistantStep
        if text.startswith("Go to Printer"):
            return P.AssistantPlan(reply="ok", steps=[step(do="goto", place="L03"), step(do="photo"), step(do="home")])
        if text == "Go to the meeting room":
            return P.AssistantPlan(reply="Going there.", steps=[step(do="goto", place="S01_home")])
        if text.startswith("Run"):
            return P.AssistantPlan(reply="ok", steps=[step(do="patrol", route="office")])
        if text == "Go back and charge":
            return P.AssistantPlan(reply="ok", steps=[step(do="home")])
        return P.AssistantPlan(reply="Not here.", steps=[], problem="unknown_place" if "Go to" in text else None)


def test_sentences_for_each_place_and_route_with_the_steps_they_should_get(tmp_path):
    own = tmp_path / "mine.txt"
    own.write_text("# mine\nGo to the meeting room\n\n", encoding="utf-8")
    todo = C.cases(PLACES, ROUTES, "en", C.own_sentences(own))
    assert [c.text for c in todo] == ["Go to Printer, take a photo and come back", "Go to Shelf home, take a photo and come back",
                                      "Run Office round once", "Go back and charge", "Go to the rooftop helipad",
                                      "Pick up the cup on the desk", "How much battery is left?", "Go to the meeting room"]
    assert todo[0].want == [("goto", "L03"), ("photo", ""), ("home", "")] and todo[4].want == [] and todo[7].want is None
    assert todo[5].want == []  # no action picks things up: it must say it cannot
    said = []
    results = C.run(Planner(), todo, "en", said.append)
    assert [r.ok for r in results] == [True, False, True, True, True, True, True, None]
    assert said[1].startswith("WRONG") and "wanted: goto S01_home, photo, home" in said[1]
    assert said[7].startswith("-") and "steps: goto S01_home" in said[7]  # shown, not judged
    assert "[unknown_place]" in said[4]
    no_dock = C.cases(PLACES, ROUTES, "en", dos={"goto", "photo", "patrol", "wait"})
    assert no_dock[0].want == [("goto", "L03"), ("photo", "")] and "Go back and charge" not in [c.text for c in no_dock]


def test_without_a_model_there_is_nothing_to_check(tmp_path):
    said = []
    cfg = SimpleNamespace(assistant_url="", assistant_model="", assistant_key="", assistant_extra={}, assistant_fallback="",
                          assistant_decide={}, assistant_look={}, assistant_planner="model", data_dir=tmp_path)
    assert C.check(cfg, None, [], [], "en", None, said.append) == 2 and "[assistant]" in said[0]
