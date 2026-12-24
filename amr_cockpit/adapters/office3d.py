"""The simulated office in 3D, for the simulated robot's cameras (mock.py, mock_world.py).

The office was built in Blender from the floor plan the map is made from (office_layout.py; tools/office/ makes it)
with its light baked in, so drawing it is each surface's colour times its baked light: OpenGL draws it headless at
camera rate, on a GPU or, without one, on Mesa's software renderer. People are drawn on top, as tall and as wide as
the robot's lidar and person detector take them (mock_world.PERSON_R), facing the camera; the robot's light
brightens what is near, as the flat drawing did.

All OpenGL work happens on one thread of its own, shared by every simulated robot in the process. When anything is
missing (moderngl, an OpenGL device, the office's files) renderer() says why once and returns None, and the
cameras draw the flat office as before. AMR_COCKPIT_FLAT_OFFICE=1 asks for the flat office anyway (the tests do).
"""
from __future__ import annotations

import io
import json
import math
import os
import queue
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image

FILES = Path(__file__).resolve().parent / "office"
FLAT_ENV = "AMR_COCKPIT_FLAT_OFFICE"
JPEG_QUALITY = 80
WAIT_S = 5.0  # a frame not drawn by then: something is wrong with the renderer
# People: (part, colour) for what is not their shirt; the shirt is theirs.
TROUSERS, SKIN, HAIR, SHOES = (0.18, 0.22, 0.40), (0.85, 0.66, 0.55), (0.12, 0.09, 0.07), (0.10, 0.10, 0.11)
STAND_H = 1.7  # the person mesh is made this tall, then scaled to each one's height
LYING_H = 0.12  # the middle of somebody lying on the floor
LIGHT_FILL = 0.85  # how bright people are lit, next to the baked office

STATIC_VS = """#version 330
uniform mat4 mvp; uniform vec3 lo; uniform vec3 span;
in vec3 pos; in vec2 uv; in vec2 luv;  // pos and luv: 0..65535 each
out vec2 v_uv; out vec2 v_luv; out vec3 v_world;
void main() { vec3 p = lo + pos / 65535.0 * span; gl_Position = mvp * vec4(p, 1.0); v_uv = uv; v_luv = luv / 65535.0; v_world = p; }"""
STATIC_FS = """#version 330
uniform sampler2D albedo; uniform sampler2D light; uniform vec3 tint; uniform int use_tex; uniform int emit;
uniform int cut; uniform float light_max; uniform vec3 eye; uniform float lamp;
in vec2 v_uv; in vec2 v_luv; in vec3 v_world; out vec4 color;
void main() {
  vec4 a = use_tex == 1 ? texture(albedo, v_uv) : vec4(tint, 1.0);
  if (cut == 1 && a.a < 0.5) discard;
  vec3 c;
  if (emit == 1) { c = tint * 1.5; }
  else {
    vec3 l = texture(light, v_luv).rgb;
    c = pow(a.rgb, vec3(2.2)) * l * l * light_max;
    c *= 1.0 + lamp * 0.9 * exp(-distance(v_world, eye) / 1.5);   // the robot's own light
  }
  c = c / (1.0 + c);
  color = vec4(pow(c, vec3(1.0 / 2.2)), 1.0);
}"""
PEOPLE_VS = """#version 330
uniform mat4 mvp; uniform mat4 model; in vec3 pos; in vec3 normal; in vec3 rgb;
out vec3 v_rgb; out vec3 v_n; out vec3 v_world;
void main() { vec4 w = model * vec4(pos, 1.0); gl_Position = mvp * w; v_world = w.xyz;
  v_n = mat3(model) * normal; v_rgb = rgb; }"""
PEOPLE_FS = """#version 330
uniform vec3 shirt; uniform vec3 eye; uniform float lamp; uniform float fill;
in vec3 v_rgb; in vec3 v_n; in vec3 v_world; out vec4 color;
void main() {
  vec3 base = v_rgb.r < 0.0 ? shirt : v_rgb;              // the shirt is marked -1
  vec3 n = normalize(v_n);
  float lit = 0.55 + 0.45 * max(dot(n, normalize(vec3(0.2, 0.3, 1.0))), 0.0)
              + 0.25 * max(dot(n, normalize(eye - v_world)), 0.0);
  vec3 c = pow(base, vec3(2.2)) * lit * fill;
  c *= 1.0 + lamp * 0.9 * exp(-distance(v_world, eye) / 1.5);
  c = c / (1.0 + c) * 1.6;
  color = vec4(pow(c, vec3(1.0 / 2.2)), 1.0);
}"""
SHADOW_FS = """#version 330
in vec3 v_rgb; in vec3 v_n; in vec3 v_world; out vec4 color;
void main() { color = vec4(0.0, 0.0, 0.0, v_rgb.r); }"""


# ---------- the person mesh ----------

def _cylinder(r, z0, z1, cx=0.0, cy=0.0, rgb=(1, 1, 1), n=14, ry=None):
    ry = r if ry is None else ry
    out = []
    for i in range(n):
        a0, a1 = 2 * math.pi * i / n, 2 * math.pi * (i + 1) / n
        p = [(cx + r * math.cos(a), cy + ry * math.sin(a)) for a in (a0, a1)]
        nrm = [(math.cos(a), math.sin(a), 0.0) for a in (a0, a1)]
        quad = [(p[0], z0, nrm[0]), (p[1], z0, nrm[1]), (p[1], z1, nrm[1]), (p[0], z1, nrm[0])]
        for k in (0, 1, 2, 0, 2, 3):
            (x, y), z, nn = quad[k]
            out.append((x, y, z, *nn, *rgb))
        for z, nz in ((z0, -1.0), (z1, 1.0)):  # caps
            for (x, y) in ((cx, cy), p[0], p[1]):
                out.append((x, y, z, 0.0, 0.0, nz, *rgb))
    return out


def _sphere(r, cx, cy, cz, rgb, n=12, upper=False):
    out = []
    rings = range(n // 2) if not upper else range(n // 4)
    for i in rings:
        t0, t1 = math.pi * i / n * (1 if not upper else 1), math.pi * (i + 1) / n
        for j in range(n):
            p0, p1 = 2 * math.pi * j / n, 2 * math.pi * (j + 1) / n
            vs = []
            for t, p in ((t0, p0), (t0, p1), (t1, p1), (t1, p0)):
                nx, ny, nz = math.sin(t) * math.cos(p), math.sin(t) * math.sin(p), math.cos(t)
                vs.append((cx + r * nx, cy + r * ny, cz + r * nz, nx, ny, nz))
            for k in (0, 1, 2, 0, 2, 3):
                out.append((*vs[k], *rgb))
    if not upper:  # the lower half: mirror
        out += [(x, y, 2 * cz - z, nx, ny, -nz, *c) for (x, y, z, nx, ny, nz, *c) in out]
    return out


def person_mesh(radius: float) -> np.ndarray:
    """Someone STAND_H tall facing +x, no wider than `radius` round their middle: (x, y, z, normal, rgb) a vertex,
    rgb -1 where their shirt goes."""
    shirt = (-1.0, -1.0, -1.0)
    w = radius
    v = []
    v += _cylinder(0.055, 0.0, 0.07, 0.03, 0.42 * w, SHOES, ry=0.045) + _cylinder(0.055, 0.0, 0.07, 0.03, -0.42 * w, SHOES, ry=0.045)
    v += _cylinder(0.062, 0.07, 0.86, 0.0, 0.42 * w, TROUSERS) + _cylinder(0.062, 0.07, 0.86, 0.0, -0.42 * w, TROUSERS)
    v += _cylinder(0.11, 0.84, 1.42, rgb=shirt, ry=0.78 * w)
    for side in (1, -1):
        v += _cylinder(0.038, 1.0, 1.40, 0.0, side * 0.92 * w, shirt)
        v += _cylinder(0.032, 0.80, 1.0, 0.0, side * 0.92 * w, SKIN)
    v += _cylinder(0.045, 1.40, 1.50, rgb=SKIN)
    v += _sphere(0.105, 0.0, 0.0, 1.595, SKIN)
    v += _sphere(0.11, -0.01, 0.0, 1.605, HAIR, upper=True)
    return np.array(v, dtype="f4")


def _disc(r: float, n: int = 24) -> np.ndarray:
    """A soft shadow under someone: dark in the middle, gone at the edge (alpha in the colour's red)."""
    out = []
    for i in range(n):
        a0, a1 = 2 * math.pi * i / n, 2 * math.pi * (i + 1) / n
        out += [(0, 0, 0.003, 0, 0, 1, 0.45, 0, 0), (r * math.cos(a0), r * math.sin(a0), 0.003, 0, 0, 1, 0.0, 0, 0),
                (r * math.cos(a1), r * math.sin(a1), 0.003, 0, 0, 1, 0.0, 0, 0)]
    return np.array(out, dtype="f4")


# ---------- drawing ----------

def projection(x, y, yaw, h, w, hpx, fov) -> np.ndarray:
    """A level pinhole camera at (x, y, h) looking along yaw, `fov` degrees across (fx = fy, centred), as
    World.intrinsics has it."""
    f = 1 / math.tan(math.radians(fov) / 2)
    near, far = 0.03, 40.0
    proj = np.array([[f, 0, 0, 0], [0, f * w / hpx, 0, 0],
                     [0, 0, (far + near) / (near - far), 2 * far * near / (near - far)], [0, 0, -1, 0]], "f4")
    fwd = np.array([math.cos(yaw), math.sin(yaw), 0.0])
    right = np.array([math.sin(yaw), -math.cos(yaw), 0.0])
    rot = np.array([right, [0.0, 0.0, 1.0], -fwd])
    view = np.eye(4, dtype="f4")
    view[:3, :3] = rot
    view[:3, 3] = -rot @ np.array([x, y, h])
    return proj @ view


def _model(x, y, facing, height=STAND_H, scale_xy=1.0, lying=False) -> np.ndarray:
    c, s = math.cos(facing), math.sin(facing)
    k = height / STAND_H
    if lying:  # on their back: up along the body is -x in the room (turned by `facing`), their front faces up
        return np.array([[0, -s, -c * k, x + c * height / 2], [0, c, -s * k, y + s * height / 2], [1, 0, 0, LYING_H],
                         [0, 0, 0, 1]], "f4")
    return np.array([[c * scale_xy, -s * scale_xy, 0, x], [s * scale_xy, c * scale_xy, 0, y], [0, 0, k, 0],
                     [0, 0, 0, 1]], "f4")


class Renderer:
    """One OpenGL context, on its own thread, drawing the office for whoever asks."""

    def __init__(self, files: Path = FILES):
        self.files = files
        self.jobs: queue.Queue = queue.Queue()
        self.ready = threading.Event()
        self.error: str | None = None
        self.gpu = ""
        threading.Thread(target=self._run, daemon=True, name="office3d").start()
        self.ready.wait(60)
        if not self.ready.is_set():
            self.error = "the renderer did not start within a minute"

    def render(self, x: float, y: float, yaw: float, cam_h: float, light: int, width: int, height: int,
               hfov_deg: float, people=(), hands=()) -> bytes:
        done: dict = {}
        ev = threading.Event()
        self.jobs.put(((x, y, yaw, cam_h, light, width, height, hfov_deg, tuple(people), tuple(hands)), done, ev))
        if not ev.wait(WAIT_S):
            raise TimeoutError("the 3D office did not draw the frame in time")
        if "error" in done:
            raise done["error"]
        return done["jpg"]

    # ---- the renderer's thread ----
    def _run(self) -> None:
        try:
            self._setup()
        except Exception as e:  # noqa: BLE001  any of the many ways OpenGL can be missing: the flat office then
            self.error = f"{type(e).__name__}: {e}"
            self.ready.set()
            return
        self.ready.set()
        while True:
            args, done, ev = self.jobs.get()
            try:
                done["jpg"] = self._draw(*args)
            except Exception as e:  # noqa: BLE001  told to whoever asked
                done["error"] = e
            ev.set()

    def _setup(self) -> None:
        try:
            import moderngl  # here: without it the flat office is drawn
        except ImportError:
            raise RuntimeError("moderngl is not installed (pip install moderngl; on ARM it needs g++)") from None
        self.gl = moderngl
        ctx = None
        errors = []
        for index in range(4):  # the GPU when it works, else Mesa's software renderer
            try:
                # the libraries by their versioned names: the unversioned ones come only with -dev packages
                ctx = moderngl.create_context(standalone=True, backend="egl", device_index=index,
                                              libgl="libGL.so.1", libegl="libEGL.so.1")
                break
            except Exception as e:  # noqa: BLE001
                errors.append(str(e))
        if ctx is None:
            raise RuntimeError("no OpenGL device (" + "; ".join(errors[:2]) + ")")
        self.ctx = ctx
        self.gpu = ctx.info.get("GL_RENDERER", "")
        meta = json.loads((self.files / "office.json").read_text())
        mesh = np.load(self.files / "office.npz")
        self.mats = meta["materials"]
        self.light_max = float(meta["light_max"])
        self.lo, self.span = mesh["lo"].astype("f4"), (mesh["hi"] - mesh["lo"]).astype("f4")
        pos = ctx.buffer(mesh["pos"].tobytes())
        uv = ctx.buffer(mesh["uv"].tobytes())
        lm = ctx.buffer(mesh["lm"].tobytes())
        index = ctx.buffer(mesh["index"].tobytes())
        self.static = ctx.program(vertex_shader=STATIC_VS, fragment_shader=STATIC_FS)
        self.office = ctx.vertex_array(self.static, [(pos, "3u2", "pos"), (uv, "2f2", "uv"), (lm, "2u2", "luv")],
                                       index_buffer=index, index_element_size=4)
        mat = mesh["mat"]
        n = np.arange(len(self.mats))
        self.ranges = list(zip(np.searchsorted(mat, n), np.searchsorted(mat, n, side="right")))
        im = Image.open(self.files / "lightmap.jpg").convert("RGB").transpose(Image.FLIP_TOP_BOTTOM)
        self.lightmap = ctx.texture(im.size, 3, im.tobytes())
        self.lightmap.filter = (moderngl.LINEAR, moderngl.LINEAR)
        self.textures = []
        for m in self.mats:
            if "texture" not in m:
                self.textures.append(None)
                continue
            im = Image.open(self.files / m["texture"]).convert("RGBA").transpose(Image.FLIP_TOP_BOTTOM)
            t = ctx.texture(im.size, 4, im.tobytes())
            t.build_mipmaps()
            t.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
            t.anisotropy = 8.0
            self.textures.append(t)
        from .mock_world import HAND_M, PERSON_R
        self.hand_r = HAND_M  # half a hand across, as the flat office draws it
        self.people_prog = ctx.program(vertex_shader=PEOPLE_VS, fragment_shader=PEOPLE_FS)
        self.shadow_prog = ctx.program(vertex_shader=PEOPLE_VS, fragment_shader=SHADOW_FS)
        fmt = "3f 3f 3f"
        names = ("pos", "normal", "rgb")
        body = ctx.buffer(person_mesh(PERSON_R).tobytes())
        self.body = ctx.vertex_array(self.people_prog, [(body, fmt, *names)])
        hand = ctx.buffer(np.array(_sphere(1.0, 0, 0, 0, SKIN, n=10), dtype="f4").tobytes())
        self.hand = ctx.vertex_array(self.people_prog, [(hand, fmt, *names)])
        shadow = ctx.buffer(_disc(0.32).tobytes())
        self.shadow = ctx.vertex_array(self.shadow_prog, [(shadow, fmt, *names)], skip_errors=True)
        self.fbos: dict = {}
        self._draw(1.0, 1.0, 0.0, 0.1, 0, 64, 36, 100.0, (), ())  # compile and upload now, not on the first frame

    def _fbo(self, w: int, h: int):
        if (w, h) not in self.fbos:
            self.fbos[(w, h)] = self.ctx.framebuffer(color_attachments=[self.ctx.renderbuffer((w, h))],
                                                     depth_attachment=self.ctx.depth_renderbuffer((w, h)))
        return self.fbos[(w, h)]

    def _draw(self, x, y, yaw, cam_h, light, width, height, hfov_deg, people, hands) -> bytes:
        gl, ctx = self.gl, self.ctx
        fbo = self._fbo(width, height)
        fbo.use()
        fbo.clear(0.8, 0.82, 0.86, 1.0)
        ctx.enable(gl.DEPTH_TEST)
        ctx.disable(gl.BLEND)
        mvp = projection(x, y, yaw, cam_h, width, height, hfov_deg)
        mvp_b = mvp.T.astype("f4").tobytes()
        eye = (x, y, cam_h)
        lamp = light / 255
        p = self.static
        p["mvp"].write(mvp_b)
        p["lo"].value, p["span"].value = tuple(self.lo), tuple(self.span)
        p["light_max"].value, p["eye"].value, p["lamp"].value = self.light_max, eye, lamp
        p["albedo"].value, p["light"].value = 0, 1
        self.lightmap.use(1)
        for m, tex, (a, b) in zip(self.mats, self.textures, self.ranges):
            if a == b:
                continue
            if tex is not None:
                tex.use(0)
            p["use_tex"].value = int(tex is not None)
            p["tint"].value = tuple(m.get("color", (1.0, 1.0, 1.0)))
            p["emit"].value, p["cut"].value = int(m["emit"]), int(m["cut"])
            self.office.render(gl.TRIANGLES, first=int(a) * 3, vertices=int(b - a) * 3)
        if people:
            ctx.enable(gl.BLEND)
            ctx.blend_func = gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA
            ctx.depth_mask = False
            self.shadow_prog["mvp"].write(mvp_b)
            for q in people:
                self.shadow_prog["model"].write(_model(q.x, q.y, 0.0).T.tobytes())
                self.shadow.render(gl.TRIANGLES)
            ctx.depth_mask = True
            ctx.disable(gl.BLEND)
            pp = self.people_prog
            pp["mvp"].write(mvp_b)
            pp["eye"].value, pp["lamp"].value, pp["fill"].value = eye, lamp, LIGHT_FILL
            for q in people:
                facing = math.atan2(y - q.y, x - q.x)  # toward the camera
                pp["model"].write((_model(q.x, q.y, q.lies, q.height, lying=True) if q.lies is not None
                                   else _model(q.x, q.y, facing, q.height)).T.tobytes())
                pp["shirt"].value = tuple(q.shirt)
                self.body.render(gl.TRIANGLES)
            for hx, hy, hz in hands:
                pp["model"].write(np.array([[self.hand_r, 0, 0, hx], [0, self.hand_r, 0, hy], [0, 0, self.hand_r, hz],
                                            [0, 0, 0, 1]], "f4").T.tobytes())
                self.hand.render(gl.TRIANGLES)
        raw = fbo.read(components=3)
        buf = io.BytesIO()
        Image.frombytes("RGB", (width, height), raw).transpose(Image.FLIP_TOP_BOTTOM).save(buf, "JPEG",
                                                                                             quality=JPEG_QUALITY)
        return buf.getvalue()


_shared: Renderer | None = None
_failed: str | None = None
_lock = threading.Lock()


def renderer() -> Renderer | None:
    """The process's 3D office, started on first use; None (said once, with why) when it cannot be drawn."""
    global _shared, _failed
    if os.environ.get(FLAT_ENV, "") not in ("", "0"):
        return None
    with _lock:
        if _shared is not None or _failed is not None:
            return _shared
        if not (FILES / "office.npz").exists():
            _failed = f"no 3D office in {FILES}"
        else:
            r = Renderer()
            if r.error is None:
                _shared = r
                print(f"{time.strftime('%H:%M:%S')} simulated cameras: the 3D office, on {r.gpu}", flush=True)
            else:
                _failed = r.error
        if _failed is not None:
            print(f"{time.strftime('%H:%M:%S')} simulated cameras: the flat office ({_failed})", flush=True)
        return _shared
