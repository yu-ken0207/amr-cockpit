"""One step at a time for an agent (/api/agent/actions, /api/agent/step) and the MCP server over them (mcp_server.py)."""
import asyncio
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from amr_cockpit import actions, mcp_server
from amr_cockpit import protocol as P
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit, create_app


@pytest.fixture
def site(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path), MockAdapter())
    ck.start()
    end = time.monotonic() + 15
    while not (ck.map is not None and ck.places) and time.monotonic() < end:
        time.sleep(0.05)
    yield ck, TestClient(create_app(ck), client=("127.0.0.1", 5000))
    ck.close()


def step(web, **kw):
    return web.post("/api/agent/step", json={"step": kw, "by": "tester"})


def test_every_action_has_its_arguments(site):
    ck, web = site
    about = web.get("/api/agent/actions").json()
    dos = {a["do"] for a in about["actions"]}
    assert {"goto", "move", "measure", "home"} <= dos <= set(actions.TAKES) and "order" not in dos
    goto = next(a for a in about["actions"] if a["do"] == "goto")
    assert goto["schema"]["required"] == ["place"] and goto["schema"]["properties"]["place"]["type"] == "string"
    assert {"id": "desk", "name": "Desk area"}.items() <= about["places"][0].items() and about["shelf_spots"]


def test_a_step_is_done_when_it_answers_and_people_come_first(site):
    ck, web = site
    r = step(web, do="move", meters=0.6).json()
    assert r["result"] == "ok" and not ck._on_dock(), r
    assert step(web, do="measure").json()["found"].startswith("From the robot")
    x = ck.robot.get("pose")[1][0]
    far = [step(web, do="move", meters=1.0).json() for _ in range(3)]
    assert far[-1]["reason"] == "too_far" and "ask the person" in far[-1]["advice"], far  # over several calls too
    assert ck.robot.get("pose")[1][0] - x < 2.1
    assert step(web, do="goto", place="nowhere").status_code == 422
    assert step(web, do="order_delete", order="x").status_code == 422
    ck.teleop.take("somebody")
    assert step(web, do="move", meters=0.2).status_code == 409


def test_stop_ends_the_step_that_runs(site):
    ck, web = site
    threading.Timer(3.0, lambda: web.delete("/api/agent/plan")).start()
    r = step(web, do="wait", seconds=60).json()
    assert r["result"] == "stopped" and r["seconds"] < 10


def test_a_client_gets_the_robots_tools_and_photos_only_when_told_to(site, monkeypatch):
    mcp = pytest.importorskip("mcp", reason="the mcp extra")
    if not hasattr(mcp, "Client"):
        pytest.skip("an older mcp")
    ck, web = site

    def ask(self, method, path, body=None, timeout=30.0):
        r = web.request(method, path, json=body)
        if r.status_code >= 400:
            raise mcp_server.Refused(r.json()["detail"])
        return r.content
    monkeypatch.setattr(mcp_server.Cockpit, "ask", ask)

    async def talk(photos):
        async with mcp.Client(mcp_server.build(mcp_server.Cockpit("http://x", "claude"), photos)) as s:
            tools = (await s.list_tools()).tools
            place = next(t for t in tools if t.name == "goto").input_schema["properties"]["place"]
            assert "desk" in place["enum"] and "desk: Desk area" in place["description"]
            names = {t.name for t in tools}
            robot = json.loads((await s.call_tool("about", {})).content[0].text)
            shot = await s.call_tool("photo", {})
            bad = await s.call_tool("goto", {"place": "nowhere"})
            assert len(tools) == len(names)
            return names, robot, shot, bad
    names, robot, shot, bad = asyncio.run(talk(False))
    assert {"about", "stop", "goto", "move"} <= names and robot["places"]
    assert [c.type for c in shot.content] == ["text"] and "result: ok" in shot.content[0].text
    assert bad.is_error and "nowhere" in bad.content[0].text
    assert [c.type for c in asyncio.run(talk(True))[2].content] == ["text", "image"]


def test_what_a_step_reports_reads_as_text():
    rep = P.StepReport(result="failed", reason="blocked", note="held up", found="held up").model_dump()
    assert mcp_server.said(rep | {"advice": "wait"}) == "result: failed (blocked)\nadvice: wait\nheld up"
