# The simulated office in 3D

What the simulated robot's cameras show: an office built in Blender from the same floor plan as its map ([office_layout.py](../../amr_cockpit/adapters/office_layout.py)), with furniture and textures from [Poly Haven](https://polyhaven.com) (CC0) and its light baked in. Making it again is three steps; they need Blender 4 and, for the preview, `pip install moderngl`.

```
python tools/office/fetch_assets.py --cache ~/.cache/amr-cockpit-office
blender -b --python tools/office/build_office.py -- --cache ~/.cache/amr-cockpit-office --out build/office
python tools/office/preview.py build/office build/previews
python tools/office/pack_office.py build/office amr_cockpit/adapters/office
```

1. **fetch_assets.py** downloads the models and the floor texture (about 30 MB) and checks them. Which model each piece of furniture is made from is in it.
2. **build_office.py** builds the rooms from the floor plan (walls, skirting, windows, ceiling panels), puts the furniture on its footprints, joins everything that does not move into one mesh, and bakes the light into one lightmap with Cycles. It takes a few minutes at `--size 2048 --samples 128` and about half an hour at the defaults (4096, 512) on 20 CPU cores; `--cpu` bakes on the CPU, for a GPU this Blender cannot build for. It saves `office.blend` too, to open and look round.
3. **preview.py** draws what was built as the robot's front camera sees it at the dock, the desks, the printer, the meeting room and between them, and the rooms from above: look at `robot_views.jpg` before the cockpit uses it.
4. **pack_office.py** makes what was built small enough to ship in the package (about 5 MB): the mesh in 16-bit numbers, textures at 512 px, the lightmap as a JPEG, and `CREDITS.txt` from what was downloaded. The cockpit draws what is in `amr_cockpit/adapters/office/` ([office3d.py](../../amr_cockpit/adapters/office3d.py)); `preview.py --packed amr_cockpit/adapters/office previews/` draws the robot's views from it the same way, to check that packing kept the look.

## Changing the office

- **Furniture or a wall**: change `office_layout.py`. Whatever stands on the floor has a footprint there, which the map marks as occupied: what the cameras show and what the lidar sees must agree, or the robot drives through a desk on the screen. Keep new pieces against a wall, out of the places and the ways between them, and run the tests: some drive the simulated robot round this office.
- **What a piece is made from**: `MODELS` in `fetch_assets.py`. A model whose front does not face -y in its file needs its way in `FRONT` in `build_office.py`, and one with many faces a limit in `BUDGET`.
- **Light**: the panels, windows and their strength are in `build()` in `build_office.py`.
