"""The background loops end when the server shuts down: uvicorn ends the process with the signal it got, so
nothing after uvicorn.run would run (cloudflared was left behind)."""
import asyncio

from amr_cockpit.__main__ import _closing


def test_closes_on_lifespan_shutdown():
    closed, sent = [], []
    messages = [{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}]

    async def app(scope, receive, send):
        while True:
            m = await receive()
            sent.append((m["type"], len(closed)))
            if m["type"] == "lifespan.shutdown":
                return

    async def receive():
        return messages.pop(0)

    async def send(_):
        pass

    asyncio.run(_closing(app, lambda: closed.append(1))({"type": "lifespan"}, receive, send))
    assert sent == [("lifespan.startup", 0), ("lifespan.shutdown", 1)]


def test_requests_pass_through():
    seen = []

    async def app(scope, receive, send):
        seen.append(scope["type"])

    asyncio.run(_closing(app, lambda: seen.append("closed"))({"type": "http"}, None, None))
    assert seen == ["http"]
