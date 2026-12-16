"""Camera video over WebRTC: far less bandwidth than MJPEG, so the picture stays smooth on a slow link.

Optional: `pip install 'amr-cockpit[webrtc]'` brings aiortc. The page sends an SDP offer for a camera
(POST /api/webrtc/{camera}) and gets the answer back; the video then goes straight to the browser, encoded here
(VP8 or H.264, as the browser prefers) from the same frames the MJPEG stream sends, the moment each arrives.
Without STUN or TURN servers ([webrtc] ice_servers) it works where the browser can reach this machine directly, on
the same network or through a VPN such as Tailscale. A STUN server lets the two ends find their way through most
home and office routers, a TURN server relays where even that fails (docs/remote.md). Where it cannot connect, the
page falls back to MJPEG.
"""
from __future__ import annotations

import asyncio
import fractions
import time

CLOCK = 90000  # the video clock of RTP
MAX_PEERS = 8  # pages watching over WebRTC at once (each one decodes and encodes every frame)


def available() -> bool:
    try:
        import aiortc  # noqa: F401
        import av  # noqa: F401
    except ImportError:
        return False
    return True


class WebRTC:
    """The peer connections to pages, one a camera each."""

    def __init__(self, robot, ice_servers: list[dict] = ()):
        from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription

        servers = [RTCIceServer(**s) for s in ice_servers]
        self._pc_class, self._config, self._sdp = RTCPeerConnection, RTCConfiguration(iceServers=servers), RTCSessionDescription
        self.robot = robot
        self.peers: set = set()

    async def answer(self, camera_id: str, sdp: str, kind: str) -> tuple[str, str]:
        """The answer to a page's offer. Raises ValueError for an offer it cannot take, or too many pages."""
        if len(self.peers) >= MAX_PEERS:
            raise ValueError(f"already {MAX_PEERS} pages watching over WebRTC")
        pc = self._pc_class(configuration=self._config)
        self.peers.add(pc)
        track = camera_track(self.robot, camera_id)

        @pc.on("connectionstatechange")
        async def _state() -> None:
            if pc.connectionState in ("failed", "closed"):
                await self._drop(pc, track)

        try:
            pc.addTrack(track)
            await pc.setRemoteDescription(self._sdp(sdp=sdp, type=kind))
            await pc.setLocalDescription(await pc.createAnswer())  # gathers every candidate: no trickle needed
        except Exception as e:  # noqa: BLE001  a bad offer: let go of the camera and the connection
            await self._drop(pc, track)
            raise ValueError(f"could not answer the offer: {type(e).__name__}: {e}") from e
        return pc.localDescription.sdp, pc.localDescription.type

    async def _drop(self, pc, track) -> None:
        if pc in self.peers:
            self.peers.discard(pc)
            track.stop()
            await pc.close()

    async def close(self) -> None:
        await asyncio.gather(*(pc.close() for pc in list(self.peers)), return_exceptions=True)
        self.peers.clear()


_track_class = None


def camera_track(robot, camera_id: str):
    """A camera's frames as a video track (the class is made once aiortc is known to be there)."""
    global _track_class
    if _track_class is None:
        _track_class = _make_track_class()
    return _track_class(robot, camera_id)


def _make_track_class():
    import av
    from aiortc import MediaStreamTrack

    class CameraTrack(MediaStreamTrack):
        """Each new JPEG of a camera, decoded, the moment it arrives."""
        kind = "video"

        def __init__(self, robot, camera_id: str):
            super().__init__()
            self.robot, self.cam = robot, camera_id
            self.decoder = av.CodecContext.create("mjpeg", "r")
            self.started = time.time()
            self.last = 0.0
            self.fresh = asyncio.Event()
            robot.store.waiter(camera_id, asyncio.get_running_loop(), self.fresh)
            robot.store.watch(camera_id, +1)
            self.watching = True

        async def recv(self):
            while True:
                self.fresh.clear()  # before reading: a frame that arrives meanwhile sets it again
                t, jpg = self.robot.get(self.cam)
                if jpg is not None and t != self.last:
                    self.last = t
                    frames = await asyncio.to_thread(self.decoder.decode, av.Packet(jpg))
                    if frames:
                        frame = frames[-1]
                        frame.pts = int((t - self.started) * CLOCK)
                        frame.time_base = fractions.Fraction(1, CLOCK)
                        return frame
                try:
                    await asyncio.wait_for(self.fresh.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    pass

        def stop(self) -> None:
            if self.watching:
                self.watching = False
                self.robot.store.unwait(self.cam, self.fresh)
                self.robot.store.watch(self.cam, -1)
            super().stop()

    return CameraTrack
