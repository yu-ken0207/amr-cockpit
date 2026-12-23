import type { SlashChoice, SlashCommand } from "../../api/protocol";

/** What has been typed after the "/": a command's name still being typed, or a command and what follows it. */
export type Typed = { name: string; arg: string | null };

/** A row of the menu: a command, or a choice of the command typed. */
export type Row = { command: SlashCommand; choice?: SlashChoice };

/** null when it is a sentence. A full-width slash, as a Chinese or Japanese keyboard types, counts too. */
export function typed(text: string): Typed | null {
  const m = /^\s*[/／]([^\s]*)(?:\s+([\s\S]*))?$/.exec(text);
  return m ? { name: m[1] ?? "", arg: /^\s*[/／][^\s]*\s/.test(text) ? (m[2] ?? "") : null } : null;
}

const same = (a: string, b: string) => a.toLocaleLowerCase() === b.toLocaleLowerCase();
const has = (a: string, b: string) => a.toLocaleLowerCase().includes(b.trim().toLocaleLowerCase());

/** The rows for what has been typed. `words`: what the page calls a command, so it is found in the page's language. */
export function rows(t: Typed, commands: SlashCommand[], words: (c: SlashCommand) => string): Row[] {
  if (t.arg === null) {
    const starts = commands.filter((c) => c.name.toLocaleLowerCase().startsWith(t.name.toLocaleLowerCase()));
    return [...starts, ...commands.filter((c) => !starts.includes(c) && has(words(c), t.name))].map((command) => ({ command }));
  }
  const command = commands.find((c) => same(c.name, t.name));
  if (command?.arg !== "choice") return [];
  const exact = command.choices.filter((c) => same(c.name, t.arg!.trim()));
  return (exact.length ? exact : command.choices.filter((c) => has(c.name, t.arg!))).map((choice) => ({ command, choice }));
}

/** What Enter or a tap does: send it, or put this text in the box because something must follow. */
export type Next = { send: { name: string; arg: string } } | { fill: string };

export function pick(row: Row): Next {
  if (row.choice) return { send: { name: row.command.name, arg: row.choice.id } };
  return row.command.arg === "none" ? { send: { name: row.command.name, arg: "" } } : { fill: `/${row.command.name} ` };
}

/** Enter with no row to pick: the text after a command, or a command there is none of (the cockpit says so). */
export function sendTyped(t: Typed): Next {
  return { send: { name: t.name, arg: (t.arg ?? "").trim() } };
}
