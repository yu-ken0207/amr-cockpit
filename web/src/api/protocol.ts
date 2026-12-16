// Convenience names on top of the generated protocol types.
import type { Account, ChannelInfo, KeysMsg, Note, Protocol, Zone } from "./protocol.gen";

export * from "./protocol.gen";

export type ServerMsg = Protocol["server"];
export type ClientMsg = Protocol["client"];
export type Feature = Protocol["robot"]["capabilities"]["features"][number];
export type Role = Account["role"];
export type ChannelKind = ChannelInfo["kind"];
export type NoteCode = Note["code"];
/** A rectangle on the map (m): a drawing, a plan's area; a keep-out zone is one with an id and when it holds. */
export type Rect = Pick<Zone, "x1" | "y1" | "x2" | "y2">;
export type DriveKeys = Pick<KeysMsg, "up" | "down" | "left" | "right">;
export type Vec2 = [number, number];
export type Pose = [number, number, number];

export const PROTOCOL_VERSION: Protocol["protocol_version"] = 1;
