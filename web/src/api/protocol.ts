// Convenience names on top of the generated protocol types.
import type { KeysMsg, Note, Protocol } from "./protocol.gen";

export * from "./protocol.gen";

export type ServerMsg = Protocol["server"];
export type ClientMsg = Protocol["client"];
export type Feature = Protocol["robot"]["capabilities"]["features"][number];
export type NoteCode = Note["code"];
export type DriveKeys = Pick<KeysMsg, "up" | "down" | "left" | "right">;
export type Vec2 = [number, number];
export type Pose = [number, number, number];

export const PROTOCOL_VERSION: Protocol["protocol_version"] = 1;
