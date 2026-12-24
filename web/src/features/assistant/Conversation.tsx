import { mdiPencilOutline, mdiRefresh } from "@mdi/js";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { AssistantCard, AssistantLive, AssistantQuestion, AssistantStep, AssistantTurn } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useLink, useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { Icon } from "../../ui/Icon";
import { blocks, lastSaid } from "./chat";
import { useChat, useViewing } from "./chatState";
import { Composer } from "./Composer";
import { stepText, whyText } from "./steps";
import styles from "./chat.module.css";

const ICON: Record<AssistantStep["status"], string> = { todo: "", running: "", ok: "✓", failed: "✕", stopped: "■", unsure: "?", skipped: "–" };
const SHELF = ["move_shelf", "return_shelf", "deliver", "put_down"];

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

/** A conversation (docs/assistant.md, On the screen): what was said, each plan where it came up, what it needs from you now, and the
 *  input. It lives in the cockpit: leaving it stops nothing. */
export function Conversation({ openModels, wide = false }: { openModels?: () => void; wide?: boolean }) {
  const { t, lang } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { mayRun, canAct, connected, state } = useRobot();
  const { id, opened, chat, live, busy, open } = useChat();
  const [older, setOlder] = useState(false);
  const [editing, setEditing] = useState<AssistantTurn | null>(null);
  const [fill, setFill] = useState<{ text: string; n: number } | null>(null);
  const talk = useRef<HTMLDivElement>(null);
  useViewing(id);
  useEffect(() => { setOlder(false); setEditing(null); }, [id]);

  const turns = chat?.turns ?? [];
  const summed = older ? 0 : chat?.summed ?? 0;
  const shown = turns.filter((m) => m.id > summed);
  const hidden = turns.length - shown.length;
  const last = lastSaid(turns);
  const newest = turns[turns.length - 1]?.id ?? 0;
  const first = useRef(true);
  useEffect(() => { first.current = true; }, [id]);
  useLayoutEffect(() => { // a conversation opens at its end; from then on it moves there
    talk.current?.scrollTo({ top: talk.current.scrollHeight, behavior: first.current ? "auto" : "smooth" });
    if (newest) first.current = false;
  }, [id, newest, live?.state, live?.phase, live?.at]);

  const start = () => {
    const l = state?.assistant;
    if (l?.hands_off) link.send({ t: "assistant_start" }); // nothing moves: the controls stay where they are
    else if (!link.act({ t: "assistant_start" })) toast(t("toast.someoneElse"), true);
  };
  const stop = () => link.send({ t: "assistant_stop" });
  const retry = (m: AssistantTurn) => link.send({ t: "assistant_say", text: m.text, lang, chat: id, opened, photo: m.uploaded ? m.photo ?? "" : "", replaces: m.id });
  const planning = live?.state === "planning" || !!state?.assistant?.asides.includes(id);

  const line = (m: AssistantTurn) => (
    <Line key={m.id} m={m} live={live} stop={stop} openModels={openModels}>
      {m === last && mayRun && !planning && (
        <div className={styles.again}>
          <button onClick={() => setEditing(m)}><Icon path={mdiPencilOutline} size={17} />{t("chat.edit")}</button>
          <button onClick={() => retry(m)}><Icon path={mdiRefresh} size={17} />{t("chat.retry")}</button>
        </div>
      )}
    </Line>
  );

  return (
    <div className={styles.conversation}>
      <div className={styles.talk} ref={talk}>
        {!turns.length && <p className={styles.hint}>{t(mayRun ? "assistant.examples" : "assistant.viewer")}</p>}
        {!turns.length && mayRun && (
          <div className={styles.tries}>
            {(["assistant.try.1", "assistant.try.2", "assistant.try.3"] as const).map((k) => (
              <button key={k} className="btn" onClick={() => setFill({ text: t(k), n: Date.now() })}>{t(k)}</button>
            ))}
          </div>
        )}
        {(chat?.summed ?? 0) > 0 && (
          <p className={styles.fold}>{t("chat.summed", { n: older ? turns.filter((m) => m.id <= chat!.summed).length : hidden })}
            <button onClick={() => setOlder(!older)}>{t(older ? "chat.fold" : "chat.unfold")}</button></p>
        )}
        {blocks(shown).map((b) => ("turn" in b ? line(b.turn) : <Replaced key={`r${b.replaced[0]!.id}`} n={b.replaced.length}>{b.replaced.map(line)}</Replaced>))}
        {planning && <p className={styles.thinking}>{t("assistant.planning")}</p>}
        {live?.state === "running" && live.phase === "thinking" && <p className={styles.thinking}>{t("assistant.thinking")}</p>}
      </div>
      {busy && (
        <div className={styles.elsewhere}><span>{t(busy.chat ? "chat.elsewhere" : "chat.elsewhere.other", { goal: busy.goal })}</span>
          {busy.chat && <button className="btn" onClick={() => open(busy.chat)}>{t("chat.goThere")}</button>}</div>
      )}
      {live && <Needs live={live} mayRun={mayRun} canAct={canAct || (connected && !!live.hands_off)} start={start} stop={stop} />}
      {mayRun && <Composer editing={editing} stopEditing={() => setEditing(null)} fill={fill} wide={wide} />}
    </div>
  );
}

/** What was said another way later: out of the way, still there to read. */
function Replaced({ n, children }: { n: number; children: React.ReactNode }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  return (
    <>
      <p className={styles.fold}>{t("chat.replaced", { n })}<button onClick={() => setOpen(!open)}>{t(open ? "chat.fold" : "chat.unfold")}</button></p>
      {open && <div className={styles.replaced}>{children}</div>}
    </>
  );
}

function Line({ m, live, stop, openModels, children }: { m: AssistantTurn; live: AssistantLive | null; stop: () => void; openModels?: () => void; children?: React.ReactNode }) {
  const { t, note, lang } = useI18n();
  const mine = m.who === "person";
  const now = m.plan && live && live.task === m.plan.task && ["proposed", "running"].includes(live.state) ? live : null;
  const offer = now?.offer && now.state === "proposed";
  return (
    <>
      {(m.text || m.photo) && (
        <div className={mine ? styles.mine : styles.theirs}>
          {mine && m.by && <span className={styles.by}>{m.by}</span>}
          {m.text && <p>{m.text}</p>}
          {m.photo && m.taken != null && !m.uploaded && <span className={styles.by}>{t("assistant.taken", { at: takenAt(m.taken, lang) })}</span>}
          {m.photo && <a href={`api/assistant/photos/${m.photo}`} target="_blank" rel="noreferrer"><img src={`api/assistant/photos/${m.photo}`} alt="" /></a>}
          {m.opens === "models" && openModels && <button className={`btn ${styles.opens}`} onClick={openModels}>{t("assistant.openModels")}</button>}
        </div>
      )}
      {children}
      {m.why && <p className={styles.why}>{whyText(m.why, t, note)}</p>}
      {m.plan && !offer && <Plan card={m.plan} live={now} stop={stop} />}
      {m.remember && <Remember m={m} />}
    </>
  );
}

/** "Shall I remember that?", or that it does. */
function Remember({ m }: { m: AssistantTurn }) {
  const { t } = useI18n();
  const toast = useToast();
  const { mayRun } = useRobot();
  const { id } = useChat();
  if (m.remember_state === "kept") return <p className={styles.kept}>{t("chat.kept", { what: m.remember })}</p>;
  if (m.remember_state !== "asked" || !mayRun) return null;
  const answer = async (keep: boolean) => {
    const { saved, detail } = await api.answerMemory(id, m.id, keep);
    if (!saved) toast(t(detail === "full" ? "memory.full" : "assistant.offline"), true);
  };
  return (
    <div className={styles.theirs}>
      <p>{t("chat.remember", { what: m.remember })}</p>
      <div className={styles.acts}>
        <button className="btn primary" onClick={() => void answer(true)}>{t("chat.remember.yes")}</button>
        <button className="btn" onClick={() => void answer(false)}>{t("chat.remember.no")}</button>
      </div>
    </div>
  );
}

/** The cockpit's own time in seconds: a phone's clock may be off by more than the seconds counted here. */
const useNow = () => useRobot().state?.at ?? Date.now() / 1000;

/** A plan where it came up: each step done, running or to come, with how it went; while it runs, the way to stop it. */
function Plan({ card, live, stop }: { card: AssistantCard; live: AssistantLive | null; stop: () => void }) {
  const { t, note, lang } = useI18n();
  const running = live?.state === "running";
  const steps = live?.steps ?? card.steps;
  const why = live ? "" : card.why;
  const how = running ? t("chat.plan.at", { n: Math.min(live.at + 1, steps.length), of: steps.length })
    : live || card.state === "proposed" || card.state === "running" ? t("chat.plan.of", { of: steps.length })
      : why === "not_started" ? t("chat.plan.notStarted") : t(`assistant.live.${card.state}` as const);
  return (
    <div className={styles.plan}>
      <div className={styles.planHead}><b>{t("chat.plan")}</b><span>{how}</span></div>
      <ol>
        {steps.map((s, i) => {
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
      {why && why !== "not_started" && <p className={styles.why}>{why === "replaced" ? t("chat.plan.replaced") : why === "restarted" ? t("chat.plan.restarted") : whyText(why, t, note)}</p>}
      {running && <button className={`btn ${styles.stop}`} onClick={stop}>{t("chat.stopTask")}</button>}
    </div>
  );
}

/** What it needs from you now: Start, the seconds before it starts by itself, or an answer. */
function Needs({ live, mayRun, canAct, start, stop }: { live: AssistantLive; mayRun: boolean; canAct: boolean; start: () => void; stop: () => void }) {
  const { t, lang } = useI18n();
  const now = useNow();
  if (live.state === "running" && live.phase === "asking" && live.question) return <Question q={live.question} mayRun={mayRun} />;
  const change = live.state === "running" && live.phase === "waiting_start";
  if (!change && live.state !== "proposed") return null;
  const ahead = change ? live.steps.slice(live.at) : live.steps;
  const counting = live.start_at != null;
  const hint = change ? live.until != null && !counting && t("assistant.needs.until", { left: left(live.until, now) })
    : live.offer ? "" : ahead.some((s) => SHELF.includes(s.do)) && !counting ? t("chat.shelf") : "";
  return (
    <div className={styles.needs}>
      {counting ? (
        <div className={styles.count}>
          <b aria-hidden>{Math.min(3, Math.max(1, Math.ceil(live.start_at! - now)))}</b>
          <span role="status"><b>{ahead.map((s) => stepText(s, t, lang)).join(t("sep"))}</b><span>{change ? live.change : t("chat.heard", { text: live.goal })}</span></span>
        </div>
      ) : <p><b>{change ? `${t("assistant.needs.change")}${live.change}` : t(live.offer ? "assistant.bar.offer" : "chat.waiting")}</b></p>}
      {hint && <p className={styles.hint}>{hint}</p>}
      {mayRun && (
        <div className={styles.pair}>
          <button className="btn" onClick={stop}>{t(live.offer ? "assistant.offer.no" : change ? "chat.stopTask" : "assistant.cancel")}</button>
          <button className="btn primary" disabled={!canAct} title={canAct ? undefined : t("keys.hint.notOwner")} onClick={start}>
            {t(live.offer ? "assistant.offer.go" : counting ? "chat.startNow" : "assistant.start")}</button>
        </div>
      )}
    </div>
  );
}

function Question({ q, mayRun }: { q: AssistantQuestion; mayRun: boolean }) {
  const { t } = useI18n();
  const link = useLink();
  const now = useNow();
  return (
    <div className={styles.needs}>
      <p><b>{q.text}</b></p>
      {mayRun && q.options.length > 0 && (
        <div className={styles.acts}>{q.options.map((o) => <button key={o} className="btn" onClick={() => link.send({ t: "assistant_answer", id: q.id, choice: o })}>{o}</button>)}</div>
      )}
      <p className={styles.hint}>{t("assistant.question.default", { what: q.default, left: left(q.until, now) })}</p>
    </div>
  );
}
