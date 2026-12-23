"""Cameras over WebRTC (optional: needs aiortc)."""
import asyncio
import threading
import time

import pytest

pytest.importorskip("aiortc")

import uvicorn  # noqa: E402
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription  # noqa: E402

from amr_cockpit.adapters.mock import MockAdapter  # noqa: E402
from amr_cockpit.config import Config  # noqa: E402
from amr_cockpit.server import Cockpit, create_app  # noqa: E402


def test_a_page_gets_the_camera_as_video(tmp_path):
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", allow_networks=["127.0.0.0/8"])
    robot = MockAdapter()
    robot.start()  # its cameras render frames
    ck = Cockpit(cfg, robot)
    server = uvicorn.Server(uvicorn.Config(create_app(ck), host="127.0.0.1", port=0, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]

    async def watch():
        import httpx2 as httpx  # the dev extra's client

        pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        pc.addTransceiver("video", direction="recvonly")
        got: asyncio.Future = asyncio.get_running_loop().create_future()

        @pc.on("track")
        def on_track(track):
            async def first():
                frame = await track.recv()
                if not got.done():
                    got.set_result(frame)
            asyncio.ensure_future(first())

        await pc.setLocalDescription(await pc.createOffer())
        async with httpx.AsyncClient() as c:
            r = await c.post(f"http://127.0.0.1:{port}/api/webrtc/front",
                             json={"sdp": pc.localDescription.sdp, "type": "offer"})
        assert r.status_code == 200, r.text
        await pc.setRemoteDescription(RTCSessionDescription(**r.json()))
        frame = await asyncio.wait_for(got, timeout=15)
        await pc.close()
        return frame

    try:
        frame = asyncio.run(watch())
        assert frame.width > 0 and frame.height > 0
        deadline = time.time() + 5
        while (robot.store.viewers["front"] > 0 or ck.webrtc.peers) and time.time() < deadline:
            time.sleep(0.1)
        assert robot.store.viewers["front"] == 0 and not ck.webrtc.peers  # the page gone: nobody watching
    finally:
        server.should_exit = True


def test_a_bad_offer_lets_go_of_the_camera(tmp_path):
    from fastapi.testclient import TestClient
    cfg = Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok")
    ck = Cockpit(cfg, MockAdapter())
    c = TestClient(create_app(ck))
    c.post("/api/login", json={"password": "tok"})
    r = c.post("/api/webrtc/back", json={"sdp": "not an offer", "type": "offer"})
    assert r.status_code == 400
    assert ck.robot.store.viewers["back"] == 0 and not ck.webrtc.peers  # nobody keeps the camera on
