import type { Ros2Topic } from "../../api/protocol";

/** Bodies of robots people often connect: [x0, x1, y0, y1] in base_link (m), and how far round the lidar sees. */
export const PRESETS = {
  nova_carter: { name: "NVIDIA Nova Carter", body: [-0.607, 0.14, -0.25, 0.25], lidar_fov: 180 },
  turtlebot4: { name: "TurtleBot 4", body: [-0.17, 0.17, -0.17, 0.17], lidar_fov: 360 },
} as const satisfies Record<string, { name: string; body: readonly [number, number, number, number]; lidar_fov: number }>;
export type Preset = keyof typeof PRESETS | "custom";

/** The body of a preset, or of a box measured from base_link: so far ahead, so far behind, so wide. */
export function bodyOf(preset: Preset, size: { front: number; rear: number; width: number }): [number, number, number, number] {
  if (preset !== "custom") return [...PRESETS[preset].body];
  return [-size.rear, size.front, -size.width / 2, size.width / 2];
}

/** The topics of these types, by name. */
export function ofType(topics: Ros2Topic[], types: string[]): string[] {
  return topics.filter((t) => types.includes(t.type)).map((t) => t.name);
}

/** The actions of a type, from their hidden feedback topics (/navigate_to_pose/_action/feedback). */
export function actions(topics: Ros2Topic[], action: string): string[] {
  return topics.filter((t) => t.type === `${action}_FeedbackMessage` && t.name.endsWith("/_action/feedback"))
    .map((t) => t.name.slice(0, -"/_action/feedback".length));
}

/** The CameraInfo topic beside an image topic (…/image_raw[/compressed] beside …/camera_info), if there is one. */
export function cameraInfoFor(topics: Ros2Topic[], image: string): string | null {
  const infos = ofType(topics, ["sensor_msgs/msg/CameraInfo"]);
  const base = image.replace(/\/compressed$/, "").replace(/\/[^/]+$/, "");
  return infos.find((i) => i === `${base}/camera_info`) ?? null;
}
