"""tools/assistant_live.py: sentences given to a running cockpit's assistant, and followed."""
import asyncio
import importlib.util
import socket
import threading
import time
from argparse import Namespace
from pathlib import Path

import pytest
import uvicorn

from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit, create_app
from tests.test_assistant import Scripted, plan

spec = importlib.util.spec_from_file_location("assistant_live", Path(__file__).parents[1] / "tools" / "assistant_live.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


@pytest.fixture
def cockpit(tmp_path):
    ck = Cockpit(Config(data_dir=tmp_path), MockAdapter())
    ck.start()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(ck), host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    end = time.time() + 10
    while (not server.started or ck.map is None or ck.robot.get("status")[1] is None) and time.time() < end:
        time.sleep(0.05)
    yield ck, f"ws://127.0.0.1:{port}/ws"
    server.should_exit = True
    ck.close()


def args(url, *sentences, **kw):
    return Namespace(**{"sentences": list(sentences), "url": url, "go": True, "times": 1, "then": None, "after": 0.0, "max": 30.0, "lang": "en", **kw})


def test_the_plan_only_then_done_twice_over(cockpit, capsys):
    ck, url = cockpit
    wait = plan([{"do": "wait", "seconds": 1}], "I wait.")
    ck.assistant.models = Scripted([wait] * 5)
    assert asyncio.run(tool.run(args(url, "Wait a second", go=False)))
    out = capsys.readouterr().out
    assert "assistant: I wait." in out and "1. wait" in out and "running" not in out
    assert ck.assistant.live.state == "proposed"
    assert asyncio.run(tool.run(args(url, "Wait a second", "Wait once more", times=2)))
    out = capsys.readouterr().out
    assert out.count("1. wait: ok") == 4 and out.count("done, ") == 4
    assert ck.teleop.owner is None  # the controls are given back


def test_what_takes_too_long_is_stopped(cockpit, capsys):
    ck, url = cockpit
    ck.assistant.models = Scripted([plan([{"do": "wait", "seconds": 60}], "I wait.")])
    assert not asyncio.run(tool.run(args(url, "Wait a minute", "Never asked", max=2.0)))
    assert "not over after 2 s" in capsys.readouterr().out
    end = time.time() + 5
    while ck.assistant.live.state == "running" and time.time() < end:
        time.sleep(0.05)
    assert ck.assistant.live.state == "stopped" and ck.assistant.live.goal == "Wait a minute"
