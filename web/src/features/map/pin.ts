import type { Vec2 } from "../../api/protocol";

/** The sides of the map, as it is drawn (its +x to the right, +y up), and the heading towards each. */
export const SIDES = (["right", "upRight", "up", "upLeft", "left", "downLeft", "down", "downRight"] as const)
  .map((key, i) => ({ key, yaw: String(i > 4 ? (i - 8) * Math.PI / 4 : i * Math.PI / 4) }));

/** The heading the robot arrives with at the end of a route: that of its last stretch longer than a few centimetres. */
export function arrivalYaw(points: Vec2[]): number {
  const end = points.at(-1);
  if (!end) return 0;
  for (let i = points.length - 2; i >= 0; i--) {
    const dx = end[0] - points[i]![0], dy = end[1] - points[i]![1];
    if (Math.hypot(dx, dy) > 0.05) return Math.atan2(dy, dx);
  }
  return 0;
}
