"""The simulated office's floor plan: one source for its map (mock_world.py) and its 3D model (tools/office/).

Plain data, no imports: Blender reads this file too. Map metres, x to the right and y up, (0, 0) the bottom-left
inside corner. Each piece is (x0, y0, x1, y1), the footprint the lidar sees and the map marks as occupied; the 3D
model puts its piece of furniture on that footprint, so what the cameras show and what the robot bumps into agree.
"""

WIDTH_M, HEIGHT_M = 16.0, 11.0
WALL_T = 0.1  # wall thickness
CEILING_M = 2.7

# Outer walls, then the wall between the two halves (a door from y 3.0 to 4.2) and the meeting room's (door from
# x 11.0 to 12.2).
WALLS = [
    (-WALL_T, -WALL_T, WIDTH_M + WALL_T, 0.0), (-WALL_T, HEIGHT_M, WIDTH_M + WALL_T, HEIGHT_M + WALL_T),
    (-WALL_T, -WALL_T, 0.0, HEIGHT_M + WALL_T), (WIDTH_M, -WALL_T, WIDTH_M + WALL_T, HEIGHT_M + WALL_T),
    (8.0, 0.0, 8.1, 3.0), (8.0, 4.2, 8.1, 7.0),
    (8.0, 7.0, 11.0, 7.1), (12.2, 7.0, 16.0, 7.1),
]
DESKS = [(1.5, 6.5, 2.9, 7.2), (3.6, 6.5, 5.0, 7.2), (1.5, 8.6, 2.9, 9.3), (3.6, 8.6, 5.0, 9.3)]
PILLARS = [(11.8, 3.6, 12.2, 4.0)]
MEETING_TABLE = [(13.0, 8.5, 15.0, 9.5)]

# What stands on the floor besides: (kind, footprint, which way its front faces in degrees, 0 = +x, 90 = +y). Each
# hugs a wall or a corner, out of the way the robot drives; the 3D model fits the kind's model into the footprint.
FURNITURE = [
    ("cube_shelf", (0.0, 2.4, 0.4, 3.6), 0),  # left room
    ("plant_tall", (0.05, 10.35, 0.65, 10.95), 0),
    ("plant_tall", (7.35, 10.35, 7.95, 10.95), 0),
    ("drawers", (5.9, 10.5, 7.1, 11.0), 270),
    ("boxes", (2.6, 0.0, 3.4, 0.5), 90),
    ("printer", (14.05, 1.7, 14.65, 2.3), 180),  # right room: the printer the place "printer" faces
    ("steel_shelf", (8.9, 0.0, 11.3, 0.75), 90),
    ("plant_wide", (15.35, 0.05, 15.95, 0.65), 0),
    ("plant_wide", (8.15, 6.3, 8.75, 6.9), 0),
    ("drawers", (15.5, 4.9, 16.0, 6.1), 180),
    ("credenza", (8.9, 10.45, 11.4, 11.0), 270),  # meeting room
    ("screen", (15.05, 8.4, 16.0, 9.6), 180),
    ("plant_tall", (8.15, 10.35, 8.75, 10.95), 0),
]

# Everything solid, as the map has it.
SOLID = WALLS + DESKS + PILLARS + MEETING_TABLE + [f[1] for f in FURNITURE]
