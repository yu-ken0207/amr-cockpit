import { useEffect, useState } from "react";
import type { SentryEvent, SentryLive } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { ThisTime } from "../status/ThisTime";
import { useLink, useRobot, useStatic } from "../../state/robot";
import { Panel } from "../../ui/Panel";
import { useToast } from "../../ui/Toast";
import banner from "../patrol/patrol.module.css";
import styles from "../follow/follow.module.css";
import { StandingButton, useEventName } from "./Standing";

/** A sentry event a link opened (?sentry=<stretch>&event=<id>, from its Discord message). */
export interface SentryFocus { session: string; event: string }

/** 24-hour time, with the date when it is more than 20 hours away (a stretch over a weekend). */
const hhmm = (t: number) => {
  const d = new Date(t * 1000);
  const hm = d.toTimeString().slice(0, 5);
  return Math.abs(t - Date.now() / 1000) > 20 * 3600 ? `${d.getMonth() + 1}/${d.getDate()} ${hm}` : hm;
};

/** Where something was: the saved place within 3 m, or the map's coordinates. */
function useWhere() {
  const { t } = useI18n();
  const { locations } = useStatic();
  return (x: number, y: number) => {
    const near = locations.map((l) => ({ l, d: Math.hypot(l.x - x, l.y - y) })).sort((a, b) => a.d - b.d)[0];
    return near && near.d <= 3 && near.l.name ? t("sentry.near", { name: near.l.name }) : t("sentry.map", { x: x.toFixed(1), y: y.toFixed(1) });
  };
}

function phaseLine(t: (k: UiKey, p?: Record<string, string | number>) => string, s: SentryLive) {
  const phase = t(`sentry.phase.${s.phase}` as UiKey);
  return s.phase === "paused" && s.why ? t("sentry.pausedWhy", { phase, why: t(`sentry.why.${s.why}` as UiKey) }) : phase;
}

/** The sentry (sentry.py): how it is doing, what it saw (the photo, when and where) and what to do about it. The
 *  robot's live camera is the page behind it and the small map shows where the robot is. */
export function SentryPanel({ focus, openSettings }: { focus: SentryFocus | null; openSettings?: () => void }) {
  const { t } = useI18n();
  const link = useLink();
  const toast = useToast();
  const where = useWhere();
  const eventName = useEventName();
  const { state, canAct } = useRobot();
  const s = state?.sentry ?? null;
  const once = state?.sentry_once ?? null;
  const [linked, setLinked] = useState<{ session: string; ev: SentryEvent } | null>(null);
  useEffect(() => {
    if (!focus) return;
    void api.sentrySession(focus.session).then((got) => {
      const ev = got?.events.find((e) => e.id === focus.event);
      if (got && ev) setLinked({ session: got.id, ev });
    });
  }, [focus]);
  const [marked, setMarked] = useState<SentryEvent | null>(null); // the event as "a thing standing there" left it
  const live = s?.event ? { session: s.session, ev: s.event } : linked;
  const shown = live && marked?.id === live.ev.id ? { ...live, ev: marked } : live;
  const guarding = s?.phase === "guarding";
  const send = (msg: Parameters<typeof link.send>[0]) => link.send(msg);
  const start = () => { if (!link.act({ t: "sentry_start" })) toast(t("toast.someoneElse"), true); };

  return (
    <Panel title={t("sentry.title")}>
      <div className={styles.scroll}>
        <div className={styles.status} role="status">
          <div className={styles.phase}>
            <span className={`${styles.dot ?? ""} ${s ? (s.phase === "paused" ? styles.warn ?? "" : styles.go ?? "") : ""}`} />
            {s ? phaseLine(t, s) : t("sentry.off")}
          </div>
          {!s && openSettings && <div><button className="btn" onClick={openSettings}>{t("sentry.openSettings")}</button></div>}
          {s && (
            <div className={styles.line}>
              {[t("sentry.until", { at: hhmm(s.until) }),
                s.phase === "resting" && s.next_walk ? t("sentry.next", { at: hhmm(s.next_walk) }) : "",
                s.phase === "walking" && s.walk_until ? t("sentry.walkUntil", { at: hhmm(s.walk_until) }) : "",
                t("sentry.seen", { seen: s.seen, points: s.points }), t("sentry.events", { n: s.events })]
                .filter(Boolean).join(" · ")}
            </div>
          )}
          {s && <ThisTime changed={s.changed} areas={s.areas} className={styles.hint} />}
          {!s && once && (
            <>
              <div className={styles.line}>{t("sentry.planned", { at: hhmm(once.at), until: hhmm(once.until) })}</div>
              <ThisTime changed={once.changed} areas={once.areas} className={styles.hint} />
              <div><button className="btn" onClick={() => send({ t: "sentry_once_cancel" })}>{t("sentry.cancelPlanned")}</button></div>
            </>
          )}
          {s && !s.agent && <div className={styles.hint}>{t("sentry.noAgent")}</div>}
          {s?.quiet_people && <div className={styles.hint}>{t("sentry.quietOn")}</div>}
        </div>
        {shown && (
          <div className={styles.card}>
            {shown.ev.photo && (
              <a href={`api/sentry/sessions/${shown.session}/photos/${shown.ev.photo}`} target="_blank" rel="noreferrer">
                <img src={`api/sentry/sessions/${shown.session}/photos/${shown.ev.photo}`} alt={eventName(shown.ev)}
                  style={{ width: "100%", display: "block" }} />
              </a>
            )}
            <div className={styles.row}>
              <div className={styles.main}>
                <div className={styles.name}>{eventName(shown.ev)}</div>
                <div className={styles.sub}>
                  {t("sentry.event", { time: hhmm(shown.ev.at), where: shown.ev.x != null && shown.ev.y != null
                    ? where(shown.ev.x, shown.ev.y) : where(shown.ev.from_x, shown.ev.from_y) })}
                  {shown.ev.note ? ` · ${shown.ev.note}` : ""}
                </div>
              </div>
            </div>
            <div className={styles.row}><StandingButton session={shown.session} ev={shown.ev} onChange={setMarked} /></div>
          </div>
        )}
        {guarding && <div className={styles.hint}>{t("sentry.guardHint")}</div>}
        {guarding && (
          <div className={styles.acts}>
            <button className="btn primary" onClick={() => send({ t: "sentry_continue" })}>{t("sentry.continue")}</button>
            <button className="btn" onClick={() => send({ t: "sentry_home" })}>{t("sentry.home")}</button>
          </div>
        )}
        <div className={styles.acts}>
          {s && !s.quiet_people && <button className="btn" onClick={() => send({ t: "sentry_quiet" })}>{t("sentry.quiet")}</button>}
          {shown && !canAct && <button className="btn" onClick={() => send({ t: "take" })}>{t("sentry.take")}</button>}
        </div>
        <div className={styles.acts}>
          {s ? (
            <button className={`btn ${styles.danger}`} onClick={() => send({ t: "sentry_stop" })}>{t("sentry.stop")}</button>
          ) : (
            <button className="btn primary" disabled={!canAct} onClick={start}>{t("sentry.start")}</button>
          )}
        </div>
        {shown && <div className={styles.hint}>{t("sentry.liveHint")}</div>}
      </div>
    </Panel>
  );
}

/** While it has the robot out: how far it got and a way to stop; guarding something (somebody lying down, smoke),
 *  what it is and the two ways on. */
export function SentryBanner({ onOpen }: { onOpen: () => void }) {
  const { t } = useI18n();
  const link = useLink();
  const { state } = useRobot();
  const s = state?.sentry;
  if (!s) return null;
  if (s.phase === "guarding" && s.event) {
    return (
      <div className={`glass ${banner.banner}`} role="alert">
        <div className={banner.bannerHead}>{t("mode.sentry", { phase: t(`sentry.kind.${s.event.kind}`) })}</div>
        <div className={banner.nowLine}>{t("sentry.guardHint")}</div>
        <div className={banner.acts}>
          <button className="btn" onClick={onOpen}>{t("sentry.open")}</button>
          <button className="btn primary" onClick={() => link.send({ t: "sentry_continue" })}>{t("sentry.continue")}</button>
          <button className="btn" onClick={() => link.send({ t: "sentry_home" })}>{t("sentry.home")}</button>
        </div>
      </div>
    );
  }
  return (
    <div className={`glass ${banner.banner}`} role="status">
      <div className={banner.bannerHead}>{t("mode.sentry", { phase: t(`sentry.phase.${s.phase}`) })}</div>
      <div className={banner.nowLine}>
        {[t("sentry.seen", { seen: s.seen, points: s.points }),
          s.phase === "walking" && s.walk_until ? t("sentry.walkUntil", { at: hhmm(s.walk_until) }) : ""].filter(Boolean).join(" · ")}
      </div>
      <div className={banner.acts}>
        <button className="btn" onClick={onOpen}>{t("sentry.open")}</button>
        <button className={`btn ${styles.danger}`} onClick={() => link.send({ t: "sentry_stop" })}>{t("sentry.stop")}</button>
      </div>
    </div>
  );
}
