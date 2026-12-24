import { describe, expect, it } from "vitest";
import type { SlashCommand } from "../../api/protocol";
import { pick, rows, sendTyped, typed } from "./slash";

const c = (name: string, more: Partial<SlashCommand> = {}): SlashCommand => ({ name, line: "", arg: "none", optional: false, choices: [], own: false, ...more });
const all = [c("go", { arg: "choice", choices: [{ id: "p1", name: "印表機" }, { id: "p2", name: "會議室門口 M5" }, { id: "p3", name: "會議室門口" }] }),
  c("home"), c("say", { arg: "text" }), c("status")];
const words = (x: SlashCommand) => ({ go: "前往地點", home: "回充電座" })[x.name] ?? "";
const names = (text: string) => rows(typed(text)!, all, words).map((r) => r.choice?.name ?? r.command.name);

describe("slash commands", () => {
  it("tells a command from a sentence", () => {
    expect(typed("去印表機")).toBeNull();
    expect(typed("1/2 of it")).toBeNull();
    expect(typed("/")).toEqual({ name: "", arg: null });
    expect(typed("／go")).toEqual({ name: "go", arg: null });
    expect(typed("/go ")).toEqual({ name: "go", arg: "" });
    expect(typed("/say 大家好 請讓一下")).toEqual({ name: "say", arg: "大家好 請讓一下" });
  });
  it("finds commands by name or by the page's words, and choices by any part", () => {
    expect(names("/")).toEqual(["go", "home", "say", "status"]);
    expect(names("/s")).toEqual(["say", "status"]);
    expect(names("/充電")).toEqual(["home"]);
    expect(names("/go 會議室")).toEqual(["會議室門口 M5", "會議室門口"]);
    expect(names("/go 會議室門口")).toEqual(["會議室門口"]); // the very name first, not the one it begins
    expect(names("/say hi")).toEqual([]);
  });
  it("sends what is complete and asks for the rest otherwise", () => {
    const at = (text: string, i = 0) => pick(rows(typed(text)!, all, words)[i]!);
    expect(at("/home")).toEqual({ send: { name: "home", arg: "" } });
    expect(at("/go")).toEqual({ fill: "/go " });
    expect(at("/go 印")).toEqual({ send: { name: "go", arg: "p1" } });
    expect(sendTyped(typed("/say  你好 ")!)).toEqual({ send: { name: "say", arg: "你好" } });
  });
});
