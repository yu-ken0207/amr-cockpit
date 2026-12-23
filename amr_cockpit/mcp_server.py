"""The cockpit's robot as tools for an MCP client (docs/mcp.md): `python -m amr_cockpit.mcp_server`, over stdio.

One tool for each thing the assistant can do with this robot, taken from the running cockpit when a client asks, so a robot
without shelves has no shelf tools. A call runs one step in the cockpit (POST /api/agent/step), where keep-out zones, the
safety stop and people come first as ever, and brings back how it went. It has no way to the robot of its own.

Photos stay in the cockpit unless it is started with --photos: a client may send what it is given to a model in the cloud.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import sys
import urllib.error
import urllib.request

STEP_S = 1800.0  # a tour of the building
BASE = """You operate a real mobile robot through these tools, one step at a time; each tool returns once the step is over, with how it
went. Look at the result before the next step. A step that failed says why and whether trying again can help. A person who takes
the controls ends what you do: do not take the robot back, tell them. Call "about" first to see where it is and which places it knows.
Sent to find something out, do not give up at the first look. Out of view: turn, look_around, the back camera. Too small, far or half
hidden: approach it, or see it from the other_side; writing read from far off is easily misread, so read it again from close by. Nothing
there where it should be: something may stand before the camera, so move half a metre, or wait 20 s, and look again. A way that is
blocked may clear: wait, then try again."""


class Refused(Exception):
    pass


class Cockpit:
    def __init__(self, url: str, by: str):
        self.url, self.by = url.rstrip("/"), by

    def ask(self, method: str, path: str, body: dict | None = None, timeout: float = 30.0) -> bytes:
        req = urllib.request.Request(self.url + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310  the operator's own cockpit
                return r.read()
        except urllib.error.HTTPError as e:
            said = e.read().decode(errors="replace")
            try:
                said = json.loads(said)["detail"]
            except (ValueError, KeyError, TypeError):
                pass
            raise Refused(said if isinstance(said, str) else json.dumps(said)) from e
        except OSError as e:
            raise Refused(f"the cockpit does not answer at {self.url}: {e}") from e

    def about(self) -> dict:
        return json.loads(self.ask("GET", "/api/agent/actions"))

    def step(self, do: str, args: dict) -> dict:
        return json.loads(self.ask("POST", "/api/agent/step", {"step": {**args, "do": do}, "by": self.by}, STEP_S))

    def stop(self) -> None:
        self.ask("DELETE", "/api/agent/plan")

    def photo(self, path: str) -> bytes:
        return self.ask("GET", f"/api/assistant/photos/{path}")


def said(rep: dict) -> str:
    """A step's report as the client's model reads it."""
    lines = [f"result: {rep['result']}" + (f" ({rep['reason']})" if rep.get("reason") else "")]
    lines += [f"advice: {rep['advice']}"] if rep.get("advice") else []
    lines += [text for text in dict.fromkeys((rep.get("note"), rep.get("found"))) if text]
    lines += [f"the robot now: {rep['robot']}"] if rep.get("robot") else []
    return "\n".join(lines)


def named(schema: dict, about: dict) -> dict:
    """A tool's arguments with the ids it may be given and whose they are: a client that has not asked for the list went by the
    name and gave up (2026-12-23)."""
    out = json.loads(json.dumps(schema))
    for arg, key in (("place", "places"), ("route", "routes"), ("shelf", "shelves"), ("via", "places")):
        field, known = out["properties"].get(arg), about[key]
        if field is None or not known:
            continue
        (field.setdefault("items", {}) if arg == "via" else field)["enum"] = [k["id"] for k in known]
        field["description"] = ", ".join(f"{k['id']}: {k['name']}" for k in known)
    return out


def build(ck: Cockpit, photos: bool):
    from mcp import types  # noqa: PLC0415  the optional [mcp] extra
    from mcp.server.lowlevel import Server  # noqa: PLC0415

    none = {"type": "object", "properties": {}}

    def text(t: str) -> types.TextContent:
        return types.TextContent(type="text", text=t)

    async def tools(ctx, params) -> types.ListToolsResult:
        about = await asyncio.to_thread(ck.about)
        return types.ListToolsResult(tools=[
            types.Tool(name="about", description="What the robot is, where it is now, and the places, routes and shelves it knows, with their ids.",
                       input_schema=none, annotations=types.ToolAnnotations(read_only_hint=True)),
            types.Tool(name="stop", description="Stop the robot where it stands and end the step that is running.", input_schema=none),
            *(types.Tool(name=a["do"], description=a["line"], input_schema=named(a["schema"], about),
                         annotations=types.ToolAnnotations(read_only_hint=a["reads"])) for a in about["actions"])])

    async def call(ctx, params) -> types.CallToolResult:
        try:
            return types.CallToolResult(content=await done(params.name, params.arguments or {}))
        except Refused as e:
            return types.CallToolResult(content=[text(f"refused: {e}")], is_error=True)

    async def done(name: str, args: dict) -> list:
        if name == "about":
            about = await asyncio.to_thread(ck.about)
            return [text(json.dumps({k: v for k, v in about.items() if k != "actions"}, ensure_ascii=False, indent=1))]
        if name == "stop":
            await asyncio.to_thread(ck.stop)
            return [text("stopped")]
        try:
            rep = await asyncio.to_thread(ck.step, name, args)
        except asyncio.CancelledError:  # the client gave the call up: the robot does not go on without it
            await asyncio.shield(asyncio.to_thread(ck.stop))
            raise
        out: list = [text(said(rep))]
        if photos and rep.get("photo"):
            jpg = await asyncio.to_thread(ck.photo, rep["photo"])
            out.append(types.ImageContent(type="image", data=base64.b64encode(jpg).decode(), mime_type="image/jpeg"))
        return out

    return Server("amr-cockpit", instructions=BASE, on_list_tools=tools, on_call_tool=call)


async def serve(server) -> None:
    from mcp.server.stdio import stdio_server  # noqa: PLC0415
    async with stdio_server() as (r, w):
        await server.run(r, w, server.create_initialization_options())


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m amr_cockpit.mcp_server", description="The cockpit's robot as MCP tools (docs/mcp.md).")
    ap.add_argument("--cockpit", default="http://127.0.0.1:8960")
    ap.add_argument("--by", default="mcp", help="the name its steps go by in the cockpit")
    ap.add_argument("--photos", action="store_true", help="hand the photos (people masked) to the client too, which may send them to its model in the cloud")
    args = ap.parse_args()
    try:
        server = build(Cockpit(args.cockpit, args.by), args.photos)
    except ImportError:
        print("the mcp package is not installed: pip install 'amr-cockpit[mcp]'", file=sys.stderr)
        return 1
    asyncio.run(serve(server))
    return 0


if __name__ == "__main__":
    sys.exit(main())
