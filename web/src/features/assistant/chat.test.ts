import { describe, expect, it } from "vitest";
import type { AssistantChatInfo, AssistantTurn } from "../../api/protocol";
import { blocks, grouped, lastSaid, mention } from "./chat";

const turn = (id: number, who: "person" | "assistant", text: string, replaced = false) => ({ id, who, text, replaced }) as AssistantTurn;

describe("conversations", () => {
  it("are listed by day, the pinned first", () => {
    const now = new Date(2026, 2, 10, 9), at = (d: number, h: number) => +new Date(2026, 2, d, h) / 1000;
    const c = (id: string, t: number, pinned = false) => ({ id, at: t, pinned }) as AssistantChatInfo;
    const got = grouped([c("p", at(1, 1), true), c("a", at(10, 0)), c("b", at(9, 23)), c("c", at(8, 23))], now);
    expect(got.map(([g, l]) => [g, l.map((x) => x.id)])).toEqual([["pinned", ["p"]], ["today", ["a"]], ["yesterday", ["b"]], ["earlier", ["c"]]]);
  });

  it("fold what was said another way", () => {
    const turns = [turn(1, "person", "a"), turn(2, "person", "b", true), turn(3, "assistant", "c", true), turn(4, "person", "d")];
    expect(blocks(turns).map((b) => ("turn" in b ? b.turn.id : b.replaced.map((t) => t.id)))).toEqual([1, [2, 3], 4]);
    expect(lastSaid(turns)?.id).toBe(4);
    expect(lastSaid([...turns, turn(5, "person", "/home")])).toBeNull();
  });

  it("take a place after an @", () => {
    expect(mention("go to @pri", 10)).toEqual({ from: 6, word: "pri" });
    expect(mention("去＠印 看看", 3)).toEqual({ from: 1, word: "印" });
    expect(mention("go to @printer now", 18)).toBeNull();
  });
});
