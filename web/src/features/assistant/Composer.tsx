import { mdiArrowUp, mdiClose, mdiImageOutline, mdiMapMarkerOutline, mdiMicrophoneOutline, mdiPackageVariantClosed, mdiStop } from "@mdi/js";
import { useEffect, useRef, useState } from "react";
import type { AssistantTurn, SlashCommand } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { useLink, useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { Icon } from "../../ui/Icon";
import { mention } from "./chat";
import { useChat } from "./chatState";
import { pick, rows, sendTyped, typed, type Next } from "./slash";
import { useListening } from "./useListening";
import styles from "./chat.module.css";

const LISTEN_S = 15; // a spoken sentence longer than this is cut
const DOCK = "home";
const DRAFT = "assistant-draft"; // what is written and not sent, kept in this tab when the page is left or loaded again
const draft = () => { try { return sessionStorage.getItem(DRAFT) ?? ""; } catch { return ""; } };

/** Where a sentence is written, spoken, or given a photo; "@" picks a place, "/" a command. `editing`: the sentence said another way. */
export function Composer({ editing, stopEditing, fill, wide }: { editing: AssistantTurn | null; stopEditing: () => void; fill: { text: string; n: number } | null; wide: boolean }) {
  const { t, lang } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { state, hello, connected } = useRobot();
  const { locations, shelves } = useStatic();
  const { id, opened, live, auto, setAuto } = useChat();
  const [text, setText] = useState(draft);
  const [cursor, setCursor] = useState(0);
  const [photo, setPhoto] = useState("");
  const [busy, setBusy] = useState<"" | "listening" | "hearing" | "sending">("");
  const recorder = useRef<MediaRecorder | null>(null);
  const field = useRef<HTMLInputElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const canHear = !!hello?.voice && typeof MediaRecorder !== "undefined" && !!navigator.mediaDevices?.getUserMedia;
  const planning = state?.assistant?.state === "planning";
  const write = (next: string, at = next.length) => {
    setText(next);
    setCursor(at);
    requestAnimationFrame(() => { field.current?.focus(); field.current?.setSelectionRange(at, at); });
  };
  const gone = useRef(false);
  useEffect(() => {
    gone.current = false;
    return () => { gone.current = true; recorder.current?.stop(); }; // left while speaking: the microphone goes off, nothing is sent
  }, []);
  useEffect(() => { if (editing) { write(editing.text); setPhoto(editing.uploaded ? editing.photo ?? "" : ""); } }, [editing]);
  useEffect(() => { if (fill) write(fill.text); }, [fill]);

  // "/": the commands (docs/assistant.md, Slash commands); "@": the places and shelves, with how far or where they are
  const [commands, setCommands] = useState<SlashCommand[] | null>(null);
  const [row, setRow] = useState(0);
  const slash = typed(text);
  const slashing = slash !== null;
  const words = (c: SlashCommand) => c.line || t(`assistant.slash.${c.name}` as UiKey);
  const menu = slash && commands ? rows(slash, commands, words) : [];
  const at = slashing ? null : mention(text, cursor);
  const has = (name: string) => name.toLocaleLowerCase().includes((at?.word ?? "").toLocaleLowerCase());
  const pose = state?.pose;
  const far = (p: { x: number; y: number }) => (pose ? Math.hypot(p.x - pose[0], p.y - pose[1]) : null);
  const spots = !at ? [] : [
    ...locations.filter((p) => p.id !== DOCK && has(p.name)).map((p) => ({ name: p.name, icon: mdiMapMarkerOutline, m: far(p) }))
      .sort((a, b) => (a.m ?? 0) - (b.m ?? 0)),
    ...shelves.filter((s) => has(s.name)).map((s) => ({ name: s.name, icon: mdiPackageVariantClosed, m: far(s) })),
  ];
  const count = at ? spots.length : menu.length;
  const picked = Math.min(row, count - 1);
  const chosen = menu[picked];
  useEffect(() => { if (slashing) void api.slashCommands().then((got) => setCommands(got?.commands ?? [])); }, [slashing]);
  useEffect(() => setRow(0), [text]);
  useEffect(() => {
    if (editing) return;
    try { if (text) sessionStorage.setItem(DRAFT, text); else sessionStorage.removeItem(DRAFT); } catch { /* private mode: not kept */ }
  }, [text, editing]);

  const clear = () => { setText(""); setCursor(0); setPhoto(""); stopEditing(); };
  const go = (next: Next) => {
    if ("fill" in next) { write(next.fill); return; }
    if (!connected) { toast(t("assistant.offline"), true); return; }
    link.send({ t: "assistant_command", ...next.send, lang, chat: id, opened });
    clear();
  };
  const take = (name: string) => {
    if (!at) return;
    const before = text.slice(0, at.from) + name + " ";
    write(before + text.slice(cursor), before.length);
  };
  const say = (raw: string) => {
    const said = raw.trim() || (photo ? t("chat.photo.ask") : "");
    if (!said) return;
    if (slash && raw === text) { go(chosen ? pick(chosen) : sendTyped(slash)); return; }
    if (!connected) { toast(t("assistant.offline"), true); return; }
    link.send({ t: "assistant_say", text: said, lang, chat: id, opened, photo, replaces: editing?.id ?? null, about: false });
    clear();
  };
  const send = async (f: File | undefined) => {
    if (!f) return;
    setBusy("sending");
    const { saved, detail } = await api.sendChatPhoto(f);
    setBusy("");
    if (saved) { setPhoto(saved.photo); field.current?.focus(); } else toast(t(detail === "offline" ? "assistant.offline" : "chat.photo.bad"), true);
  };

  const asking = useRef(false);
  const listen = async () => {
    if (recorder.current) { recorder.current.stop(); return; }
    if (asking.current) return; // the browser still asks whether it may
    asking.current = true;
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      toast(t("assistant.noMic"), true);
      return;
    } finally {
      asking.current = false;
    }
    if (gone.current) { stream.getTracks().forEach((k) => k.stop()); return; }
    const rec = new MediaRecorder(stream);
    const parts: Blob[] = [];
    const cut = setTimeout(() => rec.stop(), LISTEN_S * 1000);
    rec.ondataavailable = (e) => { if (e.data.size) parts.push(e.data); };
    rec.onstop = async () => {
      clearTimeout(cut);
      stream.getTracks().forEach((k) => k.stop());
      recorder.current = null;
      if (gone.current) return;
      setBusy("hearing");
      const { saved, detail } = await api.assistantHear(new Blob(parts, { type: rec.mimeType }), lang);
      setBusy("");
      if (!saved) { toast(t(detail === "could_not_hear" ? "assistant.notHeard" : "assistant.offline"), true); return; }
      if (!saved.text) { toast(t("assistant.nothingHeard")); return; }
      sayNow.current(saved.text);
    };
    recorder.current = rec;
    rec.start();
    setBusy("listening");
  };
  const sayNow = useRef(say); // heard seconds later: said in the conversation shown by then
  sayNow.current = say;
  const ears = useListening(busy === "listening" || busy === "hearing", (heard) => // what is being typed stays as it is
    link.send({ t: "assistant_say", text: heard.text, lang, chat: id, opened, photo: "", replaces: null, about: heard.about }));

  return (
    <div className={styles.composer}>
      {at && spots.length > 0 && (
        <ul className={styles.choices} role="listbox" id="input-menu" aria-label={t("chat.places")}>
          {spots.map((s, i) => (
            <li key={`${s.icon}${s.name}`} id={`input-${i}`} role="option" aria-selected={i === picked}
              ref={i === picked ? (el) => el?.scrollIntoView({ block: "nearest" }) : undefined}
              onPointerDown={(e) => e.preventDefault()} onClick={() => take(s.name)}>
              <Icon path={s.icon} size={22} /><b>{s.name}</b>{s.m != null && <span>{s.m.toFixed(1)} {t("patrol.set.metres")}</span>}
            </li>
          ))}
        </ul>
      )}
      {slash && commands && (menu.length > 0 || slash.arg === null) && (
        <ul className={styles.choices} role="listbox" id="input-menu" aria-label={t("assistant.slash.title")}>
          {menu.map((r, i) => (
            <li key={r.choice?.id ?? r.command.name} id={`input-${i}`} role="option" aria-selected={i === picked}
              ref={i === picked ? (el) => el?.scrollIntoView({ block: "nearest" }) : undefined}
              onPointerDown={(e) => e.preventDefault()} onClick={() => go(pick(r))}>
              {r.choice ? <b>{r.choice.name}</b> : <><b>/{r.command.name}</b><span>{words(r.command)}</span></>}
            </li>
          ))}
          {menu.length === 0 && <li>{t("assistant.slash.none")}</li>}
        </ul>
      )}
      <div className={styles.mode}>
        <div role="radiogroup" aria-label={t("chat.mode")}>
          {([false, true] as const).map((on) => (
            <button key={String(on)} role="radio" aria-checked={auto === on} onClick={() => setAuto(on)}>{t(on ? "chat.auto" : "chat.manual")}</button>
          ))}
        </div>
        <span>{t(auto ? "chat.auto.hint" : "chat.manual.hint")}</span>
        {hello?.voice && <button className={styles.always} aria-pressed={ears.state !== "off"} onClick={ears.toggle}>{t("listen.always")}</button>}
      </div>
      {ears.state !== "off" && (
        <p className={styles.hears} role="status">{t(ears.state === "starting" ? "listen.starting" : ears.open ? "listen.open" : "listen.on", { name: ears.name })}</p>
      )}
      {ears.ask && (
        <div className={styles.forMe} role="alert"><p><b>{t("listen.ask")}</b>{ears.ask.text}</p>
          <button className="btn primary" onClick={() => ears.answer(true)}>{t("listen.yes")}</button>
          <button className="btn" onClick={() => ears.answer(false)}>{t("listen.no")}</button></div>
      )}
      {editing && <p className={styles.editing}>{t("chat.editing")}<button onClick={clear}>{t("assistant.cancel")}</button></p>}
      {photo && (
        <div className={styles.sent}><img src={`api/assistant/photos/${photo}`} alt="" />
          <button className={styles.icon} aria-label={t("chat.photo.remove")} onClick={() => setPhoto("")}><Icon path={mdiClose} size={20} /></button></div>
      )}
      <div className={styles.input}>
        <button className={styles.icon} disabled={!!busy} aria-label={t("chat.photo")} title={t("chat.photo")} onClick={() => file.current?.click()}><Icon path={mdiImageOutline} /></button>
        <input ref={file} type="file" accept="image/jpeg,image/png,image/webp" hidden onChange={(e) => { void send(e.target.files?.[0]); e.target.value = ""; }} />
        <input ref={field} role="combobox" aria-expanded={count > 0} aria-controls="input-menu" aria-label={t("assistant.placeholder")}
          aria-activedescendant={count ? `input-${picked}` : undefined} autoComplete="off" maxLength={500} value={text} disabled={busy === "listening" || busy === "hearing"}
          placeholder={busy ? t(`assistant.busy.${busy}`) : t(live?.state === "running" ? "assistant.placeholder.running" : wide ? "assistant.placeholder" : "chat.placeholder")}
          onChange={(e) => { setText(e.target.value); setCursor(e.target.selectionStart ?? e.target.value.length); }}
          onSelect={(e) => setCursor(e.currentTarget.selectionStart ?? 0)}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return;
            const place = at && spots[picked];
            if (e.key === "Enter" && place) { e.preventDefault(); take(place.name); }
            else if (e.key === "Enter") { if (!planning || slash) say(text); }
            else if (e.key === "Escape" && (slash || editing)) { e.stopPropagation(); clear(); }
            else if (count && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
              e.preventDefault();
              setRow((picked + (e.key === "ArrowDown" ? 1 : count - 1)) % count);
            } else if (e.key === "Tab" && place) { e.preventDefault(); take(place.name); }
            else if (e.key === "Tab" && chosen) {
              e.preventDefault();
              write(`/${chosen.command.name}${chosen.choice ? ` ${chosen.choice.name}` : chosen.command.arg === "none" ? "" : " "}`);
            }
          }} />
        {hello?.voice && (
          <button className={`${styles.icon} ${busy === "listening" ? styles.listening : ""}`} disabled={!canHear || busy === "hearing" || busy === "sending"}
            aria-label={t(busy === "listening" ? "assistant.mic.stop" : "assistant.mic")}
            title={t(canHear ? "assistant.mic.hint" : "assistant.mic.secure")} aria-pressed={busy === "listening"} onClick={listen}>
            <Icon path={busy === "listening" ? mdiStop : mdiMicrophoneOutline} />
          </button>
        )}
        <button className={styles.go} disabled={!!busy || (!text.trim() && !photo) || (planning && !slash)} aria-label={t("assistant.send")} title={t("assistant.send")} onClick={() => say(text)}>
          <Icon path={mdiArrowUp} />
        </button>
      </div>
    </div>
  );
}
