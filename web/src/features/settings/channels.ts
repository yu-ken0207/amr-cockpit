import type { ChannelKind } from "../../api/protocol";

/** Names that are the same in every language; "webhook" has words of its own. */
export const NAMES: Partial<Record<ChannelKind, string>> = { discord: "Discord", slack: "Slack", telegram: "Telegram", line: "LINE" };

export const PLACEHOLDER: Partial<Record<ChannelKind, string>> = {
  discord: "https://discord.com/api/webhooks/…", slack: "https://hooks.slack.com/services/…", telegram: "1234567890:AA…",
  webhook: "https://…",
};

/** The channels that can mention somebody, and those that are told whom a message is for. */
export const mentions = (k: ChannelKind): "discord" | "slack" | null => (k === "discord" || k === "slack" ? k : null);
export const targets = (k: ChannelKind): "telegram" | "line" | null => (k === "telegram" || k === "line" ? k : null);
