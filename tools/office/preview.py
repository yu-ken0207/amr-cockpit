"""Look at a built office before the cockpit uses it: what the robot's camera sees at a few places, and the rooms from
eye height. See README.md in this folder.

    python tools/office/preview.py build/office previews/

Draws what build_office.py exported (mesh.npz, materials.json, the textures, lightmap.npy) with OpenGL, headless:
the robot's front camera (480x270, 100 degrees, 9 cm above the floor) at the dock, the desks, the printer, the
meeting room and so on, then the three rooms from 2.4 m up. Writes one JPEG a view and robot_views.jpg, the robot's
views on one sheet. Needs moderngl (pip install moderngl); without a GPU, Mesa's software renderer does.

    python tools/office/preview.py --packed amr_cockpit/adapters/office previews/

draws what pack_office.py made instead, the way the cockpit does (adapters/office3d.py, with someone clapping in the
aisle): the robot's views only, to see that packing kept the look.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import moderngl
import numpy as np
from PIL import Image

# (name, x, y, heading in degrees): the robot's camera at the simulated office's places and between them.
ROBOT_VIEWS = [("dock", 1.2, 1.2, 0), ("desk", 3.3, 5.6, 90), ("aisle", 0.8, 7.9, 0), ("printer", 13.5, 2.0, 0),
               ("meeting", 12.0, 9.4, 0), ("door", 6.5, 3.6, 0), ("right_room", 9.0, 1.5, 45), ("cart_home", 6.5, 1.2, 90)]
# (name, x, y, heading, height, pitch in degrees): the rooms from above, to see the furniture and where it stands.
ROOM_VIEWS = [("over_left", 7.5, 0.5, 125, 2.4, -28), ("over_right", 8.6, 0.6, 50, 2.4, -28),
              ("over_meeting", 9.0, 7.6, 25, 2.3, -25)]
CAM_H, CAM_W, CAM_HPX, CAM_FOV = 0.09, 480, 270, 100.0

VERTEX = """#version 330
uniform mat4 mvp; in vec3 pos; in vec2 uv; in vec2 luv; out vec2 v_uv; out vec2 v_luv;
void main() { gl_Position = mvp * vec4(pos, 1.0); v_uv = uv; v_luv = luv; }"""
# Each surface is its colour times the baked light; lights themselves (panels, windows) their own colour.
FRAGMENT = """#version 330
uniform sampler2D albedo; uniform sampler2D light; uniform vec3 tint; uniform int use_tex; uniform int emit;
uniform int cut; uniform float expo;
in vec2 v_uv; in vec2 v_luv; out vec4 color;
void main() {
  vec4 a = use_tex == 1 ? texture(albedo, v_uv) : vec4(tint, 1.0);
  if (cut == 1 && a.a < 0.5) discard;
  vec3 c = emit == 1 ? tint * 1.5 : pow(a.rgb, vec3(2.2)) * texture(light, v_luv).rgb * expo;
  c = c / (1.0 + c);
  color = vec4(pow(c, vec3(1.0 / 2.2)), 1.0);
}"""


def context() -> moderngl.Context:
    """A headless OpenGL context: the GPU if there is one that works, else Mesa's software renderer."""
    errors = []
    for index in range(4):
        try:
            return moderngl.create_context(standalone=True, backend="egl", device_index=index)
        except Exception as e:  # noqa: BLE001  the next device may work
            errors.append(f"device {index}: {e}")
    raise RuntimeError("no OpenGL device: " + "; ".join(errors))


def view_matrix(x, y, yaw, h, w, hpx, fov, pitch=0.0) -> bytes:
    f = 1 / math.tan(math.radians(fov) / 2)
    near, far = 0.03, 40.0
    proj = np.array([[f, 0, 0, 0], [0, f * w / hpx, 0, 0],
                     [0, 0, (far + near) / (near - far), 2 * far * near / (near - far)], [0, 0, -1, 0]], "f4")
    fwd = np.array([math.cos(yaw) * math.cos(pitch), math.sin(yaw) * math.cos(pitch), math.sin(pitch)])
    right = np.cross(fwd, [0, 0, 1.0])
    right /= np.linalg.norm(right)
    rot = np.array([right, np.cross(right, fwd), -fwd])
    view = np.eye(4, dtype="f4")
    view[:3, :3] = rot
    view[:3, 3] = -rot @ np.array([x, y, h])
    return (proj @ view).T.astype("f4").tobytes()


class Office:
    def __init__(self, ctx: moderngl.Context, build: Path, exposure: float):
        self.ctx, self.exposure = ctx, exposure
        mesh = np.load(build / "mesh.npz")
        self.mats = json.loads((build / "materials.json").read_text())
        data = np.hstack([mesh["pos"], mesh["uv"], mesh["lm"]]).astype("f4")
        self.prog = ctx.program(vertex_shader=VERTEX, fragment_shader=FRAGMENT)
        self.vao = ctx.vertex_array(self.prog, [(ctx.buffer(data.tobytes()), "3f 2f 2f", "pos", "uv", "luv")])
        lm = np.load(build / "lightmap.npy").astype("f4")  # rows bottom first, as OpenGL wants them
        self.light = ctx.texture((lm.shape[1], lm.shape[0]), 3, np.ascontiguousarray(lm).tobytes(), dtype="f4")
        self.textures = []
        for m in self.mats:
            if "texture" not in m:
                self.textures.append(None)
                continue
            im = Image.open(build / m["texture"]).convert("RGBA").transpose(Image.FLIP_TOP_BOTTOM)
            t = ctx.texture(im.size, 4, im.tobytes())
            t.build_mipmaps()
            t.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
            t.anisotropy = 8.0
            self.textures.append(t)
        n = np.arange(len(self.mats))  # the triangles come sorted by material: one draw each
        self.ranges = list(zip(np.searchsorted(mesh["mat"], n), np.searchsorted(mesh["mat"], n, side="right")))
        self.triangles = len(mesh["mat"])

    def draw(self, x, y, yaw_deg, h=CAM_H, w=CAM_W, hpx=CAM_HPX, fov=CAM_FOV, pitch_deg=0.0) -> Image.Image:
        fbo = self.ctx.framebuffer(color_attachments=[self.ctx.renderbuffer((w, hpx))],
                                   depth_attachment=self.ctx.depth_renderbuffer((w, hpx)))
        fbo.use()
        fbo.clear(0, 0, 0, 1)
        self.ctx.enable(moderngl.DEPTH_TEST)
        p = self.prog
        p["mvp"].write(view_matrix(x, y, math.radians(yaw_deg), h, w, hpx, fov, math.radians(pitch_deg)))
        p["expo"].value, p["albedo"].value, p["light"].value = self.exposure, 0, 1
        self.light.use(1)
        for m, tex, (a, b) in zip(self.mats, self.textures, self.ranges):
            if a == b:
                continue
            if tex is not None:
                tex.use(0)
            p["use_tex"].value = int(tex is not None)
            p["tint"].value = tuple(m.get("color", (1.0, 1.0, 1.0)))
            p["emit"].value, p["cut"].value = int(m["emit"]), int(m["cut"])
            self.vao.render(moderngl.TRIANGLES, first=int(a) * 3, vertices=int(b - a) * 3)
        img = Image.frombytes("RGB", (w, hpx), fbo.read(components=3)).transpose(Image.FLIP_TOP_BOTTOM)
        fbo.release()
        return img


def main(build: Path, out: Path, exposure: float) -> None:
    ctx = context()
    office = Office(ctx, build, exposure)
    print(f"{office.triangles} triangles on {ctx.info['GL_RENDERER']}", flush=True)
    out.mkdir(parents=True, exist_ok=True)
    views = []
    for name, x, y, yaw in ROBOT_VIEWS:
        img = office.draw(x, y, yaw)
        img.save(out / f"{name}.jpg", quality=90)
        views.append(img)
    for name, x, y, yaw, h, pitch in ROOM_VIEWS:
        office.draw(x, y, yaw, h=h, w=960, hpx=540, fov=95.0, pitch_deg=pitch).save(out / f"{name}.jpg", quality=90)
    sheet = Image.new("RGB", (CAM_W * 2, CAM_HPX * ((len(views) + 1) // 2)))
    for i, img in enumerate(views):
        sheet.paste(img, ((i % 2) * CAM_W, (i // 2) * CAM_HPX))
    sheet.save(out / "robot_views.jpg", quality=88)
    print(f"{len(views) + len(ROOM_VIEWS)} views in {out}", flush=True)


def main_packed(packed: Path, out: Path) -> None:
    import io
    import math
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from amr_cockpit.adapters import office3d
    from amr_cockpit.adapters.mock_world import Person
    r = office3d.Renderer(packed)
    if r.error:
        raise SystemExit(r.error)
    print(f"the packed office on {r.gpu}", flush=True)
    out.mkdir(parents=True, exist_ok=True)
    views = []
    for name, x, y, yaw in ROBOT_VIEWS:
        a = math.radians(yaw)
        people = [Person(x + 2.2 * math.cos(a), y + 2.2 * math.sin(a), clap_hz=1.0)] if name == "aisle" else []
        hands = [(x + 2.0 * math.cos(a), y + 2.0 * math.sin(a), 0.94)] if people else []
        img = Image.open(io.BytesIO(r.render(x, y, a, CAM_H, 60, CAM_W, CAM_HPX, CAM_FOV, people, hands)))
        img.save(out / f"{name}.jpg", quality=90)
        views.append(img)
    sheet = Image.new("RGB", (CAM_W * 2, CAM_HPX * ((len(views) + 1) // 2)))
    for i, img in enumerate(views):
        sheet.paste(img, ((i % 2) * CAM_W, (i // 2) * CAM_HPX))
    sheet.save(out / "robot_views.jpg", quality=88)
    print(f"{len(views)} views in {out}", flush=True)


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("build", type=Path, help="what build_office.py wrote (--out), or with --packed what pack_office.py did")
    a.add_argument("out", type=Path, help="where the pictures go")
    a.add_argument("--exposure", type=float, default=1.0, help="brighter above 1, darker below")
    a.add_argument("--packed", action="store_true", help="draw what pack_office.py made, as the cockpit does")
    args = a.parse_args()
    if args.packed:
        main_packed(args.build, args.out)
    else:
        main(args.build, args.out, args.exposure)
