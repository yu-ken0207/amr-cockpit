"""Download the simulated office's models and textures from Poly Haven (all CC0) into a cache folder.

    python tools/office/fetch_assets.py --cache ~/.cache/amr-cockpit-office

What each piece of furniture is made from is ASSETS below; build_office.py reads them from the cache. Files already
there with the right checksum are kept.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import urllib.request
from pathlib import Path

API = "https://api.polyhaven.com/files/"
UA = {"User-Agent": "amr-cockpit-office-builder"}

# Poly Haven models, by what build_office.py calls them.
MODELS = {
    "desk": "metal_office_desk",
    "chair": "dining_chair_02",
    "cube_shelf": "wooden_display_shelves_01",
    "plant_tall": "potted_plant_01",
    "plant_wide": "potted_plant_02",
    "boxes": "cardboard_box_01",
    "steel_shelf": "steel_frame_shelves_03",
    "drawers": "drawer_cabinet",
    "credenza": "modern_wooden_cabinet",
    "screen": "projector_screen",
    "clock": "wall_clock",
    "picture": "hanging_picture_frame_01",
}
# Poly Haven textures (the colour map only: the light is baked).
TEXTURES = {"floor": "laminate_floor_02"}


def get(url: str) -> bytes:
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read()


def fetch(url: str, md5: str, to: Path) -> None:
    if to.exists() and hashlib.md5(to.read_bytes()).hexdigest() == md5:
        return
    to.parent.mkdir(parents=True, exist_ok=True)
    data = get(url)
    if hashlib.md5(data).hexdigest() != md5:
        raise RuntimeError(f"{url}: checksum differs")
    to.write_bytes(data)


def main(cache: Path, res: str) -> None:
    credits = {}
    for name, asset in MODELS.items():
        files = json.loads(get(API + asset))["gltf"][res]["gltf"]
        folder = cache / "models" / asset
        fetch(files["url"], files["md5"], folder / f"{asset}.gltf")
        for rel, f in files["include"].items():
            fetch(f["url"], f["md5"], folder / rel)
        credits[name] = asset
        print(f"{name}: {asset}", flush=True)
    for name, asset in TEXTURES.items():
        files = json.loads(get(API + asset))["Diffuse"][res]["jpg"]
        fetch(files["url"], files["md5"], cache / "textures" / f"{asset}.jpg")
        credits[name] = asset
        print(f"{name}: {asset}", flush=True)
    (cache / "assets.json").write_text(json.dumps({"source": "https://polyhaven.com (CC0)", "assets": credits},
                                                  indent=1))


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("--cache", type=Path, default=Path.home() / ".cache" / "amr-cockpit-office")
    a.add_argument("--res", default="1k", choices=["1k", "2k"])
    args = a.parse_args()
    main(args.cache.expanduser(), args.res)
