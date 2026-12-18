"""Build the simulated office in Blender from its floor plan, bake its light, and export it for the cockpit.

    blender -b --python tools/office/build_office.py -- --cache ~/.cache/amr-cockpit-office --out build/office

The floor plan is amr_cockpit/adapters/office_layout.py, the same the simulated robot's map is made from; the models
and textures come from fetch_assets.py. The light (ceiling panels, windows, what bounces off the walls) is baked with
Cycles into one lightmap, so drawing the office needs no lighting at all: each surface is its colour times the
lightmap. Writes to --out: mesh.npz (triangles: positions, colour and lightmap uv, material), materials.json, the
colour textures, lightmap.npy (linear, float16) and office.blend; pack_office.py makes the cockpit's file of them.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import shutil
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("office_layout", HERE.parent.parent / "amr_cockpit" / "adapters" / "office_layout.py")
L = importlib.util.module_from_spec(spec)
spec.loader.exec_module(L)
sys.path.insert(0, str(HERE))
from fetch_assets import MODELS, TEXTURES  # noqa: E402

H = L.CEILING_M
SKIRT_H, SKIRT_T = 0.08, 0.012
# Which way each model's front faces in its own file (degrees, 0 = +x): Poly Haven's face -y, some face +x.
FRONT = {"cube_shelf": 0, "chair": -90, "picture": 90}
# Most faces one copy of a model keeps (a software renderer draws the whole office ten times a second).
BUDGET = {"plant_tall": 14000, "plant_wide": 12000, "chair": 3000, "boxes": 1500, "desk": 5000, "drawers": 5000,
          "credenza": 5000, "steel_shelf": 6000, "screen": 4000, "cube_shelf": 3000, "clock": 1500, "picture": 1500}


def args():
    a = argparse.ArgumentParser()
    a.add_argument("--cache", type=Path, required=True)
    a.add_argument("--out", type=Path, required=True)
    a.add_argument("--samples", type=int, default=512)
    a.add_argument("--size", type=int, default=4096)
    a.add_argument("--cpu", action="store_true", help="bake on the CPU (a GPU this Blender cannot build for fails)")
    return a.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])


# ---------- materials ----------

def image_material(name: str, path: Path) -> bpy.types.Material:
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    tex = m.node_tree.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(str(path))
    m.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.8
    return m


def flat_material(name: str, rgb, rough: float = 0.6, emit=None, strength: float = 0.0) -> bpy.types.Material:
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*rgb, 1.0)
    bsdf.inputs["Roughness"].default_value = rough
    if emit is not None:
        bsdf.inputs["Emission Color"].default_value = (*emit, 1.0)
        bsdf.inputs["Emission Strength"].default_value = strength
    m["emit"] = emit is not None
    return m


# ---------- geometry ----------

def box(name: str, x0, y0, z0, x1, y1, z1, mat, tile: float = 2.0, skip=()) -> bpy.types.Object:
    """A box with uv in metres over `tile` (textures repeat every `tile` m), its faces all outward."""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    v = [bm.verts.new(p) for p in [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
                                   (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]]
    faces = {"bottom": (0, 3, 2, 1), "top": (4, 5, 6, 7), "front": (0, 1, 5, 4), "back": (2, 3, 7, 6),
             "left": (3, 0, 4, 7), "right": (1, 2, 6, 5)}
    uv = bm.loops.layers.uv.new("UVMap")
    for key, idx in faces.items():
        if key in skip:
            continue
        f = bm.faces.new([v[i] for i in idx])
        n = f.normal
        for loop in f.loops:
            p = loop.vert.co
            if abs(n.z) > 0.5:
                loop[uv].uv = (p.x / tile, p.y / tile)
            elif abs(n.x) > 0.5:
                loop[uv].uv = (p.y / tile, p.z / tile)
            else:
                loop[uv].uv = (p.x / tile, p.z / tile)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mat)
    o = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(o)
    return o


def plane(name: str, corners, mat) -> bpy.types.Object:
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(c) for c in corners], [], [(0, 1, 2, 3)])
    uv = me.uv_layers.new(name="UVMap")
    for i, (u, w) in enumerate(((0, 0), (1, 0), (1, 1), (0, 1))):
        uv.data[i].uv = (u, w)
    me.materials.append(mat)
    o = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(o)
    return o


def import_model(kind: str, cache: Path) -> bpy.types.Object:
    """One copy of a model, joined into one object, at most BUDGET faces, front along +y... as FRONT says."""
    asset = MODELS[kind]
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(cache / "models" / asset / f"{asset}.gltf"))
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == "MESH"]
    names = [e.name for e in new]
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    for o in meshes:  # keep where the hierarchy put them, then drop the empties
        mw = o.matrix_world.copy()
        o.parent = None
        o.matrix_world = mw
    bpy.ops.object.make_single_user(object=True, obdata=True)
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    if len(meshes) > 1:
        bpy.ops.object.join()
    o = bpy.context.view_layer.objects.active
    keep = o.name
    for name in names:  # what join left: the empties
        if name != keep and name in bpy.data.objects:
            bpy.data.objects.remove(bpy.data.objects[name])
    if o.data.uv_layers:
        o.data.uv_layers[0].name = "UVMap"
    faces = len(o.data.polygons)
    if faces > BUDGET.get(kind, 4000):
        mod = o.modifiers.new("decimate", "DECIMATE")
        mod.ratio = BUDGET.get(kind, 4000) / faces
        bpy.ops.object.modifier_apply(modifier=mod.name)
    o.name = kind
    return o


def place(o: bpy.types.Object, kind: str, foot, facing_deg: float, z: float = 0.0, stretch: bool = False) -> None:
    """Turn the model so its front faces `facing_deg`, scale it into the footprint (never up, unless `stretch`), and
    stand it at its centre on z."""
    turn = math.radians(facing_deg - FRONT.get(kind, -90))
    o.matrix_world = Matrix.Rotation(turn, 4, "Z") @ o.matrix_world
    bpy.context.view_layer.update()
    pts = [o.matrix_world @ Vector(c) for c in o.bound_box]
    mn = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    mx = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    fw, fd = foot[2] - foot[0], foot[3] - foot[1]
    sx, sy = fw / (mx.x - mn.x), fd / (mx.y - mn.y)
    if stretch:
        scale = Matrix.Diagonal((sx, sy, 1.0, 1.0))
    else:
        s = min(1.0, sx, sy)
        scale = Matrix.Diagonal((s, s, s, 1.0))
    centre = Vector(((mn.x + mx.x) / 2, (mn.y + mx.y) / 2, mn.z))
    o.matrix_world = (Matrix.Translation(Vector(((foot[0] + foot[2]) / 2, (foot[1] + foot[3]) / 2, z))) @ scale
                      @ Matrix.Translation(-centre) @ o.matrix_world)


# ---------- the office ----------

def build(cache: Path) -> None:
    tex = {k: cache / "textures" / f"{v}.jpg" for k, v in TEXTURES.items()}
    floor = image_material("floor", tex["floor"])
    wall = flat_material("wall", (0.80, 0.79, 0.76), 0.85)  # painted: plain, the light gives it its shading
    ceiling = flat_material("ceiling", (0.86, 0.86, 0.85), 0.9)
    skirt = flat_material("skirting", (0.32, 0.32, 0.33), 0.5)
    frame = flat_material("frame", (0.55, 0.56, 0.58), 0.4)
    panel = flat_material("light_panel", (1, 1, 1), emit=(1.0, 0.97, 0.92), strength=8.0)
    sky = flat_material("window", (0.8, 0.9, 1.0), emit=(0.82, 0.9, 1.0), strength=4.0)
    plastic = flat_material("printer", (0.86, 0.86, 0.85), 0.45)
    dark = flat_material("dark_plastic", (0.06, 0.06, 0.07), 0.35)
    screen = flat_material("monitor_screen", (0.02, 0.025, 0.03), 0.15)
    wood = flat_material("table_top", (0.62, 0.48, 0.34), 0.5)
    metal = flat_material("table_leg", (0.25, 0.25, 0.27), 0.35)

    W, D = L.WIDTH_M, L.HEIGHT_M
    box("floor", 0, 0, -0.02, W, D, 0, floor, tile=1.2, skip=("bottom",))
    box("ceiling", 0, 0, H, W, D, H + 0.02, ceiling, tile=2.0, skip=("top",))
    for i, (x0, y0, x1, y1) in enumerate(L.WALLS + L.PILLARS):
        box(f"wall{i}", x0, y0, 0, x1, y1, H, wall, tile=2.0)
        box(f"skirt{i}", x0 - SKIRT_T, y0 - SKIRT_T, 0, x1 + SKIRT_T, y1 + SKIRT_T, SKIRT_H, skirt, tile=1.0)

    # Light: panels in the ceiling, windows in the outer walls.
    panels = [(x, y) for x in (2.0, 6.0) for y in (2.0, 5.5, 9.0)] + [(x, y) for x in (10.0, 14.0) for y in (2.0, 5.0)] \
        + [(10.5, 9.0), (14.0, 9.0)]
    for i, (x, y) in enumerate(panels):
        plane(f"panel{i}", [(x - 0.3, y - 0.6, H - 0.005), (x - 0.3, y + 0.6, H - 0.005),
                            (x + 0.3, y + 0.6, H - 0.005), (x + 0.3, y - 0.6, H - 0.005)], panel)
        lamp = bpy.data.lights.new(f"panel{i}", "AREA")
        lamp.shape, lamp.size, lamp.size_y, lamp.energy = "RECTANGLE", 0.6, 1.2, 70.0
        lamp.color = (1.0, 0.97, 0.92)
        lo = bpy.data.objects.new(f"panel_light{i}", lamp)
        lo.location = (x, y, H - 0.02)
        bpy.context.scene.collection.objects.link(lo)
    windows = [("y", D, 1.0, 3.0), ("y", D, 4.6, 6.6), ("y", D, 12.6, 15.4), ("x", W, 2.4, 4.4)]
    for i, (axis, at, a0, a1) in enumerate(windows):
        z0, z1 = 0.9, 2.3
        if axis == "y":
            c = [(a0, at - 0.004, z0), (a1, at - 0.004, z0), (a1, at - 0.004, z1), (a0, at - 0.004, z1)]
            rot, loc, sx = (math.radians(-90), 0, 0), ((a0 + a1) / 2, at - 0.05, (z0 + z1) / 2), a1 - a0
            for j, (fx0, fx1, fz0, fz1) in enumerate([(a0 - 0.05, a1 + 0.05, z0 - 0.05, z0), (a0 - 0.05, a1 + 0.05, z1, z1 + 0.05),
                                                      (a0 - 0.05, a0, z0, z1), (a1, a1 + 0.05, z0, z1), ((a0 + a1) / 2 - 0.02, (a0 + a1) / 2 + 0.02, z0, z1)]):
                box(f"wframe{i}_{j}", fx0, at - 0.03, fz0, fx1, at, fz1, frame, tile=1.0)
        else:
            c = [(at - 0.004, a1, z0), (at - 0.004, a0, z0), (at - 0.004, a0, z1), (at - 0.004, a1, z1)]
            rot, loc, sx = (0, math.radians(-90), 0), (at - 0.05, (a0 + a1) / 2, (z0 + z1) / 2), a1 - a0
            for j, (fy0, fy1, fz0, fz1) in enumerate([(a0 - 0.05, a1 + 0.05, z0 - 0.05, z0), (a0 - 0.05, a1 + 0.05, z1, z1 + 0.05),
                                                      (a0 - 0.05, a0, z0, z1), (a1, a1 + 0.05, z0, z1), ((a0 + a1) / 2 - 0.02, (a0 + a1) / 2 + 0.02, z0, z1)]):
                box(f"wframe{i}_{j}", at - 0.03, fy0, fz0, at, fy1, fz1, frame, tile=1.0)
        plane(f"window{i}", c, sky)
        lamp = bpy.data.lights.new(f"window{i}", "AREA")
        lamp.shape, lamp.size, lamp.size_y, lamp.energy = "RECTANGLE", sx, z1 - z0, 260.0
        lamp.color = (0.85, 0.92, 1.0)
        lo = bpy.data.objects.new(f"window_light{i}", lamp)
        lo.location, lo.rotation_euler = loc, rot
        bpy.context.scene.collection.objects.link(lo)
    world = bpy.data.worlds.new("world")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.6, 0.65, 0.7, 1.0)
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.15
    bpy.context.scene.world = world

    # Desks, a chair tucked under each, a monitor on each.
    for i, foot in enumerate(L.DESKS):
        facing = 90 if foot[1] < 8 else 270  # the two rows face each other across the aisle
        d = import_model("desk", cache)
        place(d, "desk", foot, facing, stretch=True)
        top = max((d.matrix_world @ Vector(c)).z for c in d.bound_box)
        cx, cy = (foot[0] + foot[2]) / 2, (foot[1] + foot[3]) / 2
        side = 1 if facing == 90 else -1
        ch = import_model("chair", cache)
        cy_chair = foot[3] - 0.22 if side > 0 else foot[1] + 0.22
        place(ch, "chair", (cx - 0.25, cy_chair - 0.29, cx + 0.25, cy_chair + 0.29), facing + 180)
        my = foot[1] + 0.12 if side > 0 else foot[3] - 0.12
        box(f"monitor{i}", cx - 0.28, my - 0.015, top + 0.12, cx + 0.28, my + 0.015, top + 0.45, dark, tile=1.0)
        face_y = my + 0.016 * side
        plane(f"monitor_screen{i}", [(cx - 0.26, face_y, top + 0.14), (cx + 0.26, face_y, top + 0.14),
                                     (cx + 0.26, face_y, top + 0.43), (cx - 0.26, face_y, top + 0.43)][::side], screen)
        box(f"monitor_stand{i}", cx - 0.03, my - 0.02 - 0.06 * side, top, cx + 0.03, my + 0.02 - 0.06 * side,
            top + 0.13, dark, tile=1.0)
        box(f"monitor_foot{i}", cx - 0.12, my - 0.09, top, cx + 0.12, my + 0.09, top + 0.012, dark, tile=1.0)

    # The meeting table, made here (no model fits), chairs round it.
    for x0, y0, x1, y1 in L.MEETING_TABLE:
        box("table_top", x0, y0, 0.71, x1, y1, 0.75, wood, tile=1.0)
        for lx, ly in ((x0 + 0.08, y0 + 0.08), (x1 - 0.08, y0 + 0.08), (x0 + 0.08, y1 - 0.08), (x1 - 0.08, y1 - 0.08)):
            box("table_leg", lx - 0.03, ly - 0.03, 0, lx + 0.03, ly + 0.03, 0.71, metal, tile=1.0)
        for k in range(3):
            cx = x0 + (x1 - x0) * (k + 0.5) / 3
            for cy, facing in ((y0 + 0.2, 90), (y1 - 0.2, 270)):
                ch = import_model("chair", cache)
                place(ch, "chair", (cx - 0.25, cy - 0.29, cx + 0.25, cy + 0.29), facing)

    # The rest of the furniture, each on its footprint.
    for i, (kind, foot, facing) in enumerate(L.FURNITURE):
        if kind == "printer":
            x0, y0, x1, y1 = foot
            box("printer_body", x0 + 0.03, y0 + 0.03, 0.06, x1 - 0.03, y1 - 0.03, 0.95, plastic, tile=1.0)
            box("printer_base", x0 + 0.05, y0 + 0.05, 0.0, x1 - 0.05, y1 - 0.05, 0.06, dark, tile=1.0)
            box("printer_tray", x0 - 0.02, y0 + 0.1, 0.55, x0 + 0.03, y1 - 0.1, 0.62, dark, tile=1.0)
            box("printer_panel", x0 - 0.01, y0 + 0.15, 0.9, x0 + 0.2, y0 + 0.4, 0.97, dark, tile=1.0)
            for k in range(3):
                box(f"printer_drawer{k}", x0, y0 + 0.08, 0.12 + k * 0.13, x0 + 0.03, y1 - 0.08, 0.13 + k * 0.13, dark, tile=1.0)
        elif kind == "boxes":
            x0, y0, x1, y1 = foot
            mid = (x0 + x1) / 2
            for k, (fx0, fx1, z) in enumerate(((x0, mid, 0.0), (mid, x1, 0.0))):
                b = import_model("boxes", cache)
                place(b, "boxes", (fx0, y0, fx1, y1), facing + 7 * k, z=z)
            b = import_model("boxes", cache)
            place(b, "boxes", (x0 + 0.15, y0, x1 - 0.15, y1), facing - 15, z=0.33)
        else:
            o = import_model(kind, cache)
            place(o, kind, foot, facing)
    # On the walls.
    c = import_model("clock", cache)
    place(c, "clock", (3.84, D - 0.06, 4.16, D), 270, z=1.95)
    for k, (y, kind) in enumerate(((6.0, "picture"), (8.6, "picture"))):
        p = import_model(kind, cache)
        place(p, kind, (0.0, y - 0.3, 0.03, y + 0.3), 0, z=1.1)


def join_all() -> bpy.types.Object:
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.make_single_user(object=True, obdata=True)
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    bpy.ops.object.join()
    office = bpy.context.view_layer.objects.active
    office.name = "office"
    for uv in list(office.data.uv_layers)[1:]:
        if uv.name != "UVMap":
            office.data.uv_layers.remove(uv)
    return office


def lightmap_uv(office: bpy.types.Object) -> None:
    lm = office.data.uv_layers.new(name="lightmap")
    office.data.uv_layers["UVMap"].active_render = True  # textures keep reading their own uv
    office.data.uv_layers.active = lm
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(60), island_margin=0.0, area_weight=0.0, scale_to_bounds=False)
    bpy.ops.uv.pack_islands(margin=0.001, rotate=True)
    bpy.ops.object.mode_set(mode="OBJECT")


def bake(office: bpy.types.Object, size: int, samples: int, cpu: bool = False) -> np.ndarray:
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = kind
            prefs.get_devices()
            if any(d.type == kind for d in prefs.devices):
                break
        except TypeError:
            continue
    for d in prefs.devices:
        d.use = d.type != "CPU"
    scene.cycles.device = "GPU" if not cpu and any(d.use for d in prefs.devices) else "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = False  # this build has no denoiser; enough samples instead
    scene.render.bake.margin = 6
    img = bpy.data.images.new("lightmap", size, size, float_buffer=True)
    for m in office.data.materials:
        node = m.node_tree.nodes.new("ShaderNodeTexImage")
        node.image = img
        m.node_tree.nodes.active = node
    bpy.ops.object.select_all(action="DESELECT")
    office.select_set(True)
    bpy.context.view_layer.objects.active = office
    print(f"baking {size}x{size}, {samples} samples on {scene.cycles.device}", flush=True)
    bpy.ops.object.bake(type="DIFFUSE", pass_filter={"DIRECT", "INDIRECT"}, use_clear=True, margin=6)
    px = np.array(img.pixels[:], dtype=np.float32).reshape(size, size, 4)[:, :, :3]
    for m in office.data.materials:  # the bake target is not part of the look
        m.node_tree.nodes.remove(m.node_tree.nodes.active)
    return px


def base_colour(m: bpy.types.Material):
    """A material's colour: (image, None) or (None, rgb); and whether it cuts out with its image's alpha."""
    bsdf = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return None, (0.7, 0.7, 0.7), False
    sock = bsdf.inputs["Base Color"]
    todo = [l.from_node for l in sock.links]
    while todo:
        n = todo.pop(0)
        if n.type == "TEX_IMAGE" and n.image is not None:
            cut = bool(bsdf.inputs["Alpha"].links)
            return n.image, None, cut
        todo += [l.from_node for s in n.inputs for l in s.links]
    return None, tuple(sock.default_value[:3]), False


def export(office: bpy.types.Object, lightmap: np.ndarray, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "textures").mkdir(exist_ok=True)
    me = office.data
    me.calc_loop_triangles()
    n = len(me.loop_triangles)
    loops = np.zeros(n * 3, dtype=np.int64)
    me.loop_triangles.foreach_get("loops", loops)
    mats = np.zeros(n, dtype=np.int64)
    me.loop_triangles.foreach_get("material_index", mats)
    vidx = np.zeros(len(me.loops), dtype=np.int64)
    me.loops.foreach_get("vertex_index", vidx)
    co = np.zeros(len(me.vertices) * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    uvs = {}
    for name in ("UVMap", "lightmap"):
        a = np.zeros(len(me.loops) * 2, dtype=np.float32)
        me.uv_layers[name].data.foreach_get("uv", a)
        uvs[name] = a.reshape(-1, 2)
    order = np.argsort(mats, kind="stable")  # one draw per material
    tl = loops.reshape(-1, 3)[order].ravel()
    np.savez_compressed(out / "mesh.npz", pos=co[vidx[tl]], uv=uvs["UVMap"][tl], lm=uvs["lightmap"][tl],
                        mat=mats[order].astype(np.int16))
    info = []
    for i, m in enumerate(me.materials):
        image, rgb, cut = base_colour(m)
        entry = {"name": m.name, "emit": bool(m.get("emit", False)), "cut": cut}
        if image is not None:
            src = Path(bpy.path.abspath(image.filepath))
            dst = f"textures/{i:02d}_{src.name}"
            shutil.copyfile(src, out / dst)
            entry["texture"] = dst
        else:
            entry["color"] = list(rgb)
        if entry["emit"]:
            bsdf = next(nd for nd in m.node_tree.nodes if nd.type == "BSDF_PRINCIPLED")
            entry["color"] = list(bsdf.inputs["Emission Color"].default_value[:3])
        info.append(entry)
    (out / "materials.json").write_text(json.dumps(info, indent=1))
    np.save(out / "lightmap.npy", lightmap.astype(np.float16))
    print(f"exported {n} triangles, {len(info)} materials", flush=True)


def main() -> None:
    a = args()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    build(a.cache)
    office = join_all()
    lightmap_uv(office)
    a.out.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(a.out / "office.blend"))
    px = bake(office, a.size, a.samples, a.cpu)
    export(office, px, a.out)
    if (a.cache / "assets.json").exists():  # what it was made from, for the credits
        shutil.copyfile(a.cache / "assets.json", a.out / "assets.json")


main()
