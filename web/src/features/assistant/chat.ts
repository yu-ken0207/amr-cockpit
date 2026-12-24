import type { AssistantChatInfo, AssistantTurn } from "../../api/protocol";

export type Group = "pinned" | "today" | "yesterday" | "earlier";

/** The list in its groups, in the order the server gave. */
export function grouped(chats: AssistantChatInfo[], now = new Date()): [Group, AssistantChatInfo[]][] {
  const today = +new Date(now.getFullYear(), now.getMonth(), now.getDate()) / 1000;
  const before = +new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1) / 1000;
  const of = (c: AssistantChatInfo): Group => (c.pinned ? "pinned" : c.at >= today ? "today" : c.at >= before ? "yesterday" : "earlier");
  return (["pinned", "today", "yesterday", "earlier"] as const)
    .map((g): [Group, AssistantChatInfo[]] => [g, chats.filter((c) => of(c) === g)]).filter(([, l]) => l.length > 0);
}

/** The lines as they are shown: those said another way later together, to unfold. */
export type Block = { turn: AssistantTurn } | { replaced: AssistantTurn[] };

export function blocks(turns: AssistantTurn[]): Block[] {
  const out: Block[] = [];
  for (const turn of turns) {
    const last = out[out.length - 1];
    if (!turn.replaced) out.push({ turn });
    else if (last && "replaced" in last) last.replaced.push(turn);
    else out.push({ replaced: [turn] });
  }
  return out;
}

/** The last thing somebody said, when it is a sentence: it can be said another way. A command does the same each time. */
export function lastSaid(turns: AssistantTurn[]): AssistantTurn | null {
  const last = [...turns].reverse().find((t) => t.who === "person" && !t.replaced);
  return last && !/^[/／]/.test(last.text) ? last : null;
}

/** What is typed after an "@" where the cursor is, and where the "@" is; null when there is none. */
export function mention(text: string, cursor: number): { from: number; word: string } | null {
  const m = /[@＠]([^\s@＠]*)$/.exec(text.slice(0, cursor));
  return m ? { from: m.index, word: m[1]! } : null;
}
