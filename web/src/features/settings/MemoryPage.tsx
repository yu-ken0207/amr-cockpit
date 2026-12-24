import { useCallback, useEffect, useState } from "react";
import type { AssistantMemory, AssistantShortcut, WayOften } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useToast } from "../../ui/Toast";
import { Hint } from "../../ui/Hint";
import { Card, Item, TextField } from "./parts";
import { whyText } from "../assistant/steps";
import s from "./settings.module.css";

const WHY = { full: "memory.full", name_taken: "shortcuts.taken", bad_name: "shortcuts.badName" } as const;

/** A change to a list kept on the server: what went wrong is said, and the list is read again. */
function useChange(load: () => void) {
  const { t } = useI18n();
  const toast = useToast();
  return async (did: Promise<{ saved: unknown; detail: string }>, said: string, undo?: () => Promise<unknown>) => {
    const { saved, detail } = await did;
    if (saved) toast(said, false, undo && { label: t("toast.undo"), run: () => void undo().then(load) });
    else toast(detail in WHY ? t(WHY[detail as keyof typeof WHY]) : t("patrol.set.saveFail", { detail }), true);
    load();
    return !!saved;
  };
}

/** Settings › Remembered: what the assistant was asked to remember, by whom and when, and what it found out by itself. */
export function MemoryPage() {
  const { t, note, lang } = useI18n();
  const when = (at: number) => new Date(at * 1000).toLocaleString(lang, { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
  const [ways, setWays] = useState<WayOften[]>([]);
  const [items, setItems] = useState<AssistantMemory[] | null>(null);
  const [text, setText] = useState("");
  const load = useCallback(() => { void api.memories().then((d) => { if (d) { setItems(d.items); setWays(d.ways ?? []); } }); }, []);
  useEffect(load, [load]);
  const change = useChange(load);
  if (!items) return null;
  const add = async () => { if (text.trim() && await change(api.saveMemory(text.trim()), t("patrol.set.saved"))) setText(""); };
  return (
    <>
      <Hint className={s.foot} more={t("memory.intro.more")}>{t("memory.intro")}</Hint>
      {items.length > 0 && (
        <Card>
          {items.map((m) => (
            <Item key={m.id} stack label={[m.by, when(m.at)].filter(Boolean).join(t("sep"))}>
              <div className="row">
                <TextField label={t("settings.memory")} value={m.text} maxLength={200} onSave={(v) => void change(api.saveMemory(v, m.id), t("patrol.set.saved"))} />
                <button className="btn" onClick={() => void change(api.removeMemory(m.id), t("memory.gone"), () => api.saveMemory(m.text))}>{t("patrol.set.remove")}</button>
              </div>
            </Item>
          ))}
        </Card>
      )}
      <Card>
        <Item label={t("memory.add")} stack>
          <div className="row">
            <input className={`field ${s.text}`} value={text} maxLength={200} aria-label={t("memory.add")} placeholder={t("memory.example")} onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) void add(); }} />
            <button className="btn primary" disabled={!text.trim()} onClick={() => void add()}>{t("chat.add")}</button>
          </div>
        </Item>
      </Card>
      {ways.length > 0 && (
        <>
          <h3 className={s.pageTitle}>{t("ways.title")}</h3>
          <Hint className={s.foot} more={t("ways.intro.more")}>{t("ways.intro")}</Hint>
          <Card>
            {ways.map((w) => (
              <Item key={w.place} stack label={t("ways.line", { place: w.name ?? "", part: w.part ? t(`ways.part.${w.part}` as const) : "", went: w.went, missed: w.missed.length })}
                hint={`${whyText(w.reason, t, note)}${t("sep")}${w.missed.map(when).join(t("changed.sep"))}`}>
                <button className="btn" onClick={() => void change(api.forgetWay(w.place ?? ""), t("memory.gone"), () => api.forgetWay(w.place ?? "", true))}>{t("patrol.set.remove")}</button>
              </Item>
            ))}
          </Card>
        </>
      )}
    </>
  );
}

/** Settings › Shortcuts: slash commands people made, each for a sentence they say often. */
export function ShortcutsPage() {
  const { t } = useI18n();
  const [items, setItems] = useState<AssistantShortcut[] | null>(null);
  const [name, setName] = useState("");
  const [text, setText] = useState("");
  const load = useCallback(() => { void api.shortcuts().then((d) => { if (d) setItems(d.items); }); }, []);
  useEffect(load, [load]);
  const change = useChange(load);
  if (!items) return null;
  const ready = name.trim() && text.trim();
  const add = async () => { if (ready && await change(api.saveShortcut(name.trim(), text.trim()), t("patrol.set.saved"))) { setName(""); setText(""); } };
  return (
    <>
      <Hint className={s.foot} more={t("shortcuts.intro.more")}>{t("shortcuts.intro")}</Hint>
      {items.length > 0 && (
        <Card>
          {items.map((c) => (
            <Item key={c.id} stack label={`/${c.name}`} hint={c.by}>
              <div className="row">
                <TextField label={`/${c.name}`} value={c.text} maxLength={500} onSave={(v) => void change(api.saveShortcut(c.name, v, c.id), t("patrol.set.saved"))} />
                <button className="btn" onClick={() => void change(api.removeShortcut(c.id), t("shortcuts.gone"), () => api.saveShortcut(c.name, c.text))}>{t("patrol.set.remove")}</button>
              </div>
            </Item>
          ))}
        </Card>
      )}
      <Card>
        <Item label={t("shortcuts.name")}>
          <input className={`field ${s.text}`} value={name} maxLength={20} aria-label={t("shortcuts.name")} placeholder={t("shortcuts.name.example")} onChange={(e) => setName(e.target.value)} />
        </Item>
        <Item label={t("shortcuts.text")} stack>
          <div className="row">
            <input className={`field ${s.text}`} value={text} maxLength={500} aria-label={t("shortcuts.text")} placeholder={t("shortcuts.text.example")} onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) void add(); }} />
            <button className="btn primary" disabled={!ready} onClick={() => void add()}>{t("chat.add")}</button>
          </div>
        </Item>
      </Card>
    </>
  );
}
