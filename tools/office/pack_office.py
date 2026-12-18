"""Pack a built office into the files the cockpit draws it from (amr_cockpit/adapters/office/). See README.md.

    python tools/office/pack_office.py build/office amr_cockpit/adapters/office

Small enough to ship in the package: vertices shared and their positions as 16-bit steps over the office (a quarter
of a millimetre), the colour textures at most --tex pixels, the lightmap at --lightmap pixels in 8 bits, its light
stored as the square root of its share of the brightest so the dark corners keep their steps.
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import numpy as np
from PIL import Image

CREDIT = """The simulated office's furniture and floor texture are from Poly Haven (https://polyhaven.com), CC0:
{assets}.
The office itself (tools/office/ in https://github.com/yu-ken0207/amr-cockpit) is under the project's licence.
"""


def main(build: Path, out: Path, tex_px: int, lm_px: int) -> None:
    mesh = np.load(build / "mesh.npz")
    mats = json.loads((build / "materials.json").read_text())
    pos, uv, lm, mat = mesh["pos"], mesh["uv"], mesh["lm"], mesh["mat"]

    # Shared vertices: the same position and both uvs once.
    key = np.hstack([pos, uv, lm]).astype(np.float32)
    uniq, index = np.unique(key, axis=0, return_inverse=True)
    lo, hi = uniq[:, :3].min(0), uniq[:, :3].max(0)
    q = np.round((uniq[:, :3] - lo) / (hi - lo) * 65535).astype(np.uint16)
    lm_uv = np.round(np.clip(uniq[:, 5:7], 0, 1) * 65535).astype(np.uint16)
    out.mkdir(parents=True, exist_ok=True)
    if (out / "textures").exists():
        shutil.rmtree(out / "textures")
    (out / "textures").mkdir()

    # Materials that look the same (a chair's, in every chair) once, and the triangles in their order.
    entries, merged, saved = [], [], {}
    for m in mats:
        look = {k: m[k] for k in ("emit", "cut")}
        if "color" in m:
            look["color"] = [round(c, 4) for c in m["color"]]
        if "texture" in m:
            stem = Path(m["texture"]).stem.split("_", 1)[1]  # without build_office's number
            name = f"textures/{stem}.{'png' if m['cut'] else 'jpg'}"
            if name not in saved:
                im = Image.open(build / m["texture"])
                im.thumbnail((tex_px, tex_px), Image.LANCZOS)
                if m["cut"]:
                    im.convert("RGBA").save(out / name, optimize=True)
                else:
                    im.convert("RGB").save(out / name, quality=85)
                saved[name] = True
            look["texture"] = name
        key = json.dumps(look, sort_keys=True)
        if key not in [json.dumps({k: v for k, v in e.items() if k != "name"}, sort_keys=True) for e in entries]:
            entries.append({"name": m["name"], **look})
        merged.append([json.dumps({k: v for k, v in e.items() if k != "name"}, sort_keys=True)
                       for e in entries].index(key))
    tri_mat = np.array(merged)[mat]
    order = np.argsort(tri_mat, kind="stable")
    tris = index.reshape(-1, 3)[order]
    np.savez_compressed(out / "office.npz", pos=q, lo=lo, hi=hi, uv=uniq[:, 3:5].astype(np.float16), lm=lm_uv,
                        index=tris.reshape(-1).astype(np.uint32), mat=tri_mat[order].astype(np.uint8))

    light = np.load(build / "lightmap.npy").astype(np.float32)
    top = float(np.percentile(light.max(axis=2), 99.9))
    enc = np.sqrt(np.clip(light / top, 0, 1))
    img = Image.fromarray((enc[::-1] * 255 + 0.5).astype(np.uint8))  # rows top first, as images are
    img = img.resize((lm_px, lm_px), Image.LANCZOS) if img.size[0] != lm_px else img
    img.save(out / "lightmap.jpg", quality=92)
    (out / "office.json").write_text(json.dumps({"materials": entries, "light_max": top}, indent=1))
    assets = json.loads((build / "assets.json").read_text())["assets"] if (build / "assets.json").exists() else {}
    (out / "CREDITS.txt").write_text(CREDIT.format(assets=", ".join(sorted(set(assets.values())))))
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
    print(f"{len(index) // 3} triangles, {len(uniq)} vertices, {len(entries)} materials: {size / 1e6:.1f} MB in {out}")


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("build", type=Path, help="what build_office.py wrote (--out)")
    a.add_argument("out", type=Path, help="normally amr_cockpit/adapters/office")
    a.add_argument("--tex", type=int, default=512, help="largest colour texture side, pixels")
    a.add_argument("--lightmap", type=int, default=4096, help="lightmap side, pixels")
    args = a.parse_args()
    main(args.build, args.out, args.tex, args.lightmap)
