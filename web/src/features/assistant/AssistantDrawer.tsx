import { useEffect, useRef, useState } from "react";
import type { AssistantLive, AssistantQuestion, AssistantStep } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useLink, useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import styles from "./assistant.module.css";
import { stepText, whyText } from "./steps";

const LISTEN_S = 15; // a spoken sentence longer than this is cut
const ICON: Record<AssistantStep["status"], string> = { todo: "", running: "", ok: "✓", failed: "✕", stopped: "■", unsure: "?", skipped: "–" };

/** Seconds left, as m:ss. */
const left = (until: number, now: number) => {
  const s = Math.max(0, Math.round(until - now));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};

/** When a photo was taken: the time, with the day unless it is today. */
const takenAt = (at: number, lang: string) => {
  const d = new Date(at * 1000);
  const time = { hour: "2-digit", minute: "2-digit", hour12: false } as const;
  return d.toLocaleString(lang, d.toDateString() === new Date().toDateString() ? time : { month: "numeric", day: "numeric", ...time });
};

/** The assistant's drawer (docs/assistant.md, On the screen): the conversation, the plan, what it needs from you,
 *  and the input. It lives in the cockpit: every page sees the same, and closing it stops nothing. */
export function AssistantDrawer({ onClose }: { onClose: () => void }) {
  const { t, note, lang } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { state, hello, mayRun, canAct, connected } = useRobot();
  const live = state?.assistant ?? null;
  const [text, setText] = useState("");
  const [busy, setBusy] = useState<"" | "listening" | "hearing">("");
  const recorder = useRef<MediaRecorder | null>(null);
  const talk = useRef<HTMLDivElement>(null);
  const canHear = !!hello?.voice && typeof MediaRecorder !== "undefined" && !!navigator.mediaDevices?.getUserMedia;
  const running = live?.state === "running";
  const turns = live?.turns.length ?? 0;

  useEffect(() => () => recorder.current?.stop(), []);
  useEffect(() => { talk.current?.scrollTo({ top: talk.current.scrollHeight, behavior: "smooth" }); }, [turns, live?.state, live?.phase]);

  const say = (raw: string) => {
    const said = raw.trim();
    if (!said) return;
    if (!connected) { toast(t("assistant.offline"), true); return; }
    link.send({ t: "assistant_say", text: said, lang });
    setText("");
  };

  const listen = async () => {
    if (recorder.current) { recorder.current.stop(); return; }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      toast(t("assistant.noMic"), true);
      return;
    }
    const rec = new MediaRecorder(stream);
    const parts: Blob[] = [];
    const cut = setTimeout(() => rec.stop(), LISTEN_S * 1000);
    rec.ondataavailable = (e) => { if (e.data.size) parts.push(e.data); };
    rec.onstop = async () => {
      clearTimeout(cut);
      stream.getTracks().forEach((k) => k.stop());
      recorder.current = null;
      setBusy("hearing");
      const { saved, detail } = await api.assistantHear(new Blob(parts, { type: rec.mimeType }), lang);
      setBusy("");
      if (!saved) { toast(t(detail === "could_not_hear" ? "assistant.notHeard" : "assistant.offline"), true); return; }
      if (!saved.text) { toast(t("assistant.nothingHeard")); return; }
      say(saved.text);
    };
    recorder.current = rec;
    rec.start();
    setBusy("listening");
  };

  const start = () => {
    if (live?.hands_off) link.send({ t: "assistant_start" }); // nothing moves: the controls stay where they are
    else if (!link.act({ t: "assistant_start" })) toast(t("toast.someoneElse"), true);
  };
  const stop = () => link.send({ t: "assistant_stop" });

  return (
    <section className={`glass ${styles.drawer}`} aria-label={t("assistant.title")}>
      <header className={styles.head}>
        <h3>{t("assistant.title")}</h3>
        <button className="btn" onClick={onClose}>{t("assistant.hide")}</button>
      </header>
      <div className={styles.talk} ref={talk}>
        {!turns && <p className={styles.hint}>{t(mayRun ? "assistant.examples" : "assistant.viewer")}</p>}
        {live?.turns.map((m, i) => (
          <div key={i} className={m.who === "person" ? styles.mine : styles.theirs}>
            {m.who === "person" && m.by && <span className={styles.by}>{m.by}</span>}
            <p>{m.text}</p>
            {m.photo && m.taken != null && <span className={styles.by}>{t("assistant.taken", { at: takenAt(m.taken, lang) })}</span>}
            {m.photo && <a href={`api/assistant/photos/${m.photo}`} target="_blank" rel="noreferrer"><img src={`api/assistant/photos/${m.photo}`} alt="" /></a>}
          </div>
        ))}
        {live?.state === "planning" && <p className={styles.thinking}>{t("assistant.planning")}</p>}
        {live && live.steps.length > 0 && !live.offer && <Plan live={live} />}
        {live && (live.state === "failed" || live.state === "stopped") && live.why && (
          <p className={styles.why}>{whyText(live.why, t, note)}</p>
        )}
      </div>
      {live && <Needs live={live} mayRun={mayRun} canAct={canAct || (connected && !!live.hands_off)} start={start} stop={stop} />}
      {mayRun && (
        <div className={styles.input}>
          <input className="field" maxLength={500} value={text} disabled={!!busy || live?.state === "planning"}
            placeholder={t(running ? "assistant.placeholder.running" : "assistant.placeholder")}
            onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing) say(text); }} />
          {hello?.voice && (
            <button className={`btn ${busy === "listening" ? styles.listening : ""}`} disabled={!canHear || busy === "hearing"}
              title={t(canHear ? "assistant.mic.hint" : "assistant.mic.secure")} aria-pressed={busy === "listening"} onClick={listen}>
              {t(busy === "listening" ? "assistant.mic.stop" : "assistant.mic")}
            </button>
          )}
          <button className="btn primary" disabled={!!busy || !text.trim() || live?.state === "planning"} onClick={() => say(text)}>
            {t("assistant.send")}
          </button>
        </div>
      )}
      {busy && <p className={styles.hint}>{t(`assistant.busy.${busy}`)}</p>}
    </section>
  );
}

/** The time now in seconds, every second. */
function useNow() {
  const [now, setNow] = useState(Date.now() / 1000);
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(id);
  }, []);
  return now;
}

/** The plan: each step done, running or to come, with how it went. */
function Plan({ live }: { live: AssistantLive }) {
  const { t, note, lang } = useI18n();
  const running = live.state === "running";
  return (
    <div className={styles.plan}>
      <div className={styles.planHead}>
        <b>{t(`assistant.live.${live.state}` as const)}</b>
        {live.by && <span className={styles.hint}>{t("assistant.by", { name: live.by })}</span>}
      </div>
      <ol className={styles.steps}>
        {live.steps.map((s, i) => {
          const now = running && i === live.at;
          return (
            <li key={i} className={`${styles[s.status]} ${now ? styles.now : ""}`}>
              <span className={styles.mark}>{now ? "" : ICON[s.status]}</span>
              <span>
                {stepText(s, t, lang)}
                {s.reason ? <em>{whyText(s.reason, t, note)}</em> : s.note && <em>{s.note}</em>}
              </span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

/** What it needs from you now: Start a plan or a big change, an answer, or only Stop. */
function Needs({ live, mayRun, canAct, start, stop }: { live: AssistantLive; mayRun: boolean; canAct: boolean; start: () => void; stop: () => void }) {
  const { t } = useI18n();
  const now = useNow();
  if (live.state === "proposed") {
    return (
      <div className={styles.needs}>
        {!live.offer && <p>{t("assistant.needs.start")}</p>}
        {mayRun && (
          <div className={styles.acts}>
            <button className="btn primary" disabled={!canAct} title={canAct ? undefined : t("keys.hint.notOwner")} onClick={start}>{t(live.offer ? "assistant.offer.go" : "assistant.start")}</button>
            <button className="btn" onClick={stop}>{t(live.offer ? "assistant.offer.no" : "assistant.cancel")}</button>
          </div>
        )}
      </div>
    );
  }
  if (live.state !== "running") return null;
  if (live.phase === "asking" && live.question) return <Question q={live.question} mayRun={mayRun} stop={stop} />;
  return (
    <div className={styles.needs}>
      {live.phase === "waiting_start" && <p><b>{t("assistant.needs.change")}</b> {live.change}</p>}
      {live.phase === "waiting_start" && live.until != null && <p className={styles.hint}>{t("assistant.needs.until", { left: left(live.until, now) })}</p>}
      {live.phase === "thinking" && <p className={styles.thinking}>{t("assistant.thinking")}</p>}
      <div className={styles.acts}>
        {live.phase === "waiting_start" && mayRun && <button className="btn primary" disabled={!canAct} onClick={start}>{t("assistant.start")}</button>}
        <button className="btn danger" onClick={stop}>{t("assistant.stop")}</button>
      </div>
    </div>
  );
}

function Question({ q, mayRun, stop }: { q: AssistantQuestion; mayRun: boolean; stop: () => void }) {
  const { t } = useI18n();
  const link = useLink();
  const now = useNow();
  const answer = (choice: string) => link.send({ t: "assistant_answer", id: q.id, choice });
  return (
    <div className={`${styles.needs} ${styles.question}`}>
      <p><b>{q.text}</b></p>
      {mayRun && q.options.length > 0 && (
        <div className={styles.acts}>{q.options.map((o) => <button key={o} className="btn" onClick={() => answer(o)}>{o}</button>)}</div>
      )}
      <p className={styles.hint}>{t("assistant.question.default", { what: q.default, left: left(q.until, now) })}</p>
      <div className={styles.acts}><button className="btn danger" onClick={stop}>{t("assistant.stop")}</button></div>
    </div>
  );
}
