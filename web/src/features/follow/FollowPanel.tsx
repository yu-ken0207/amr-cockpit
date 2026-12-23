import { useEffect, useRef, useState } from "react";
import type { FollowLive, FollowSettings } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { useFeature, useLink, useRobot } from "../../state/robot";
import { Panel } from "../../ui/Panel";
import { useToast } from "../../ui/Toast";
import banner from "../patrol/patrol.module.css";
import styles from "./follow.module.css";
import { GuidePane } from "./GuidePane";

type NumberKey = "distance_m" | "max_speed" | "max_turn" | "start_range_m" | "start_cone_deg" | "lost_after_s" | "lidar_only_s";
type SwitchKey = "search" | "same_person" | "back_camera" | "tof" | "speak";
const NUMBERS: Record<NumberKey, { min: number; max: number; step: number; unit: string }> = {
  distance_m: { min: 0.6, max: 3, step: 0.1, unit: "m" },
  max_speed: { min: 0.05, max: 1.5, step: 0.05, unit: "m/s" },
  max_turn: { min: 0.2, max: 3, step: 0.1, unit: "rad/s" },
  start_range_m: { min: 0.8, max: 6, step: 0.1, unit: "m" },
  start_cone_deg: { min: 5, max: 60, step: 5, unit: "°" },
  lost_after_s: { min: 0.3, max: 10, step: 0.1, unit: "s" },
  lidar_only_s: { min: 0.5, max: 30, step: 0.5, unit: "s" },
};
const SAVE_MS = 400;

export function phaseDot(live: FollowLive | null | undefined): string {
  const tone = !live ? "" : live.phase === "following" || live.phase === "waiting" ? styles.go : styles.warn;
  return `${styles.dot ?? ""} ${tone ?? ""}`;
}

/** Follow the person in front, or show them the way (GuidePane): start and stop, what it sees of them now, and how
 * it does it (kept on the server). */
export function FollowPanel({ start = "follow" }: { start?: "follow" | "guide" }) {
  const { t, lang, note } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { state, hello, canAct } = useRobot();
  const canGuide = useFeature("guide");
  const [mode, setMode] = useState<"follow" | "guide">(state?.guide ? "guide" : start);
  const hasTof = useFeature("depth_camera");
  const hasSpeech = useFeature("speech");
  const hasBack = !!hello?.robot.capabilities.cameras.some((c) => c.role === "back");
  const [s, setS] = useState<FollowSettings | null>(null);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => { void api.followSettings().then((v) => v && setS(v)); }, []);
  const pending = useRef<typeof s>(null);
  // closing the panel saves what is not saved yet (it waited {SAVE_MS} ms for more changes)
  useEffect(() => () => {
    window.clearTimeout(timer.current);
    if (pending.current) void api.saveFollowSettings(pending.current);
  }, []);

  const caps = hello?.robot.capabilities;
  const top: Partial<Record<NumberKey, number>> = { max_speed: caps?.max_linear, max_turn: caps?.max_angular };
  const change = (next: FollowSettings) => {
    setS(next);
    pending.current = next;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      pending.current = null;
      void api.saveFollowSettings(next).then((saved) => { if (!saved) toast(t("follow.saveFailed"), true); });
    }, SAVE_MS);
  };
  const live = state?.follow ?? null;
  const target = live?.target;

  const number = (k: NumberKey) => {
    const n = NUMBERS[k], max = Math.min(n.max, top[k] ?? n.max);
    return (
      <div className={styles.row} key={k}>
        <div className={styles.main}>
          <div className={styles.name}>{t(`follow.set.${k}` as UiKey)}</div>
          <div className={styles.sub}>{t(`follow.set.${k}.hint` as UiKey)}</div>
        </div>
        <input className="field" type="number" style={{ width: 70 }} aria-label={t(`follow.set.${k}` as UiKey)}
          min={n.min} max={max} step={n.step} value={s ? s[k] : ""}
          onChange={(e) => {
            const v = Number(e.target.value);
            if (s && Number.isFinite(v)) change({ ...s, [k]: Math.min(max, Math.max(n.min, v)) });
          }} />
        <span className={styles.unit}>{n.unit}</span>
      </div>
    );
  };
  const toggle = (k: SwitchKey) => (
    <div className={styles.row} key={k}>
      <div className={styles.main}>
        <div className={styles.name}>{t(`follow.set.${k}` as UiKey)}</div>
        <div className={styles.sub}>{t(`follow.set.${k}.hint` as UiKey)}</div>
      </div>
      <button className={`${styles.switch} ${s?.[k] ? styles.on : ""}`} role="switch" aria-checked={!!s?.[k]}
        aria-label={t(`follow.set.${k}` as UiKey)} disabled={!s} onClick={() => s && change({ ...s, [k]: !s[k] })} />
    </div>
  );

  return (
    <Panel title={t(mode === "guide" ? "guide.title" : "follow.title")}>
      <div className={styles.scroll}>
        {canGuide && (
          <div className={styles.modes} role="tablist">
            {(["follow", "guide"] as const).map((m) => (
              <button key={m} role="tab" aria-selected={mode === m} className={`btn ${mode === m ? "primary" : ""}`}
                disabled={m === "follow" ? !!state?.guide : !!state?.follow} onClick={() => setMode(m)}>
                {t(`follow.mode.${m}`)}
              </button>
            ))}
          </div>
        )}
        {mode === "guide" ? <GuidePane /> : <>
        <div className={styles.status} role="status">
          <div className={styles.phase}>
            <span className={phaseDot(live)} />
            {live ? t(`follow.phase.${live.phase}`) : t("follow.idle")}
          </div>
          {target && (
            <div className={styles.line}>
              {t("follow.where", { d: target.distance.toFixed(1), v: target.speed.toFixed(1) })}
            </div>
          )}
          {live && (
            <div className={styles.seen}>
              {(["camera", "lidar", "tof", "back_camera"] as const)
                .filter((k) => k !== "tof" || hasTof).filter((k) => k !== "back_camera" || hasBack)
                .map((k) => (
                  <span key={k} className={`${styles.tag} ${target?.seen_by.includes(k) ? styles.on : ""}`}>
                    {t(`follow.seen.${k}`)}
                  </span>
                ))}
            </div>
          )}
          {live?.note && <div className={styles.line}>{note(live.note)}</div>}
          {!live && <div className={styles.hint}>{t("follow.howTo")}</div>}
        </div>
        <div className={styles.acts}>
          {live ? (
            <button className={`btn ${styles.danger}`} onClick={() => link.send({ t: "follow_stop" })}>{t("follow.stop")}</button>
          ) : (
            <button className="btn primary" disabled={!canAct} onClick={() => {
              if (!link.act({ t: "follow_start", lang })) toast(t("toast.someoneElse"), true);
            }}>{t("follow.start")}</button>
          )}
        </div>

        <div className={styles.secHead}>{t("follow.sec.how")}</div>
        <div className={styles.card}>{(["distance_m", "max_speed", "max_turn"] as const).map(number)}</div>
        <div className={styles.secHead}>{t("follow.sec.who")}</div>
        <div className={styles.card}>
          {(["start_range_m", "start_cone_deg"] as const).map(number)}
          {toggle("same_person")}
        </div>
        <div className={styles.secHead}>{t("follow.sec.lost")}</div>
        <div className={styles.card}>
          {(["lost_after_s", "lidar_only_s"] as const).map(number)}
          {toggle("search")}
          {hasBack && toggle("back_camera")}
        </div>
        <div className={styles.secHead}>{t("follow.sec.more")}</div>
        <div className={styles.card}>
          {hasTof && toggle("tof")}
          {hasSpeech && toggle("speak")}
        </div>
        </>}
      </div>
    </Panel>
  );
}

/** While it follows someone: what it is doing and a way to stop. Replaces the navigation banner. */
export function FollowBanner() {
  const { t, note } = useI18n();
  const link = useLink();
  const { state } = useRobot();
  const live = state?.follow;
  if (!live) return null;
  const target = live.target;
  return (
    <div className={`glass ${banner.banner}`} role="status">
      <div className={banner.bannerHead}><span className={phaseDot(live)} />{t("follow.banner")}</div>
      <div className={banner.nowLine}>
        {t(`follow.phase.${live.phase}`)}
        {target && <em> · {t("follow.where", { d: target.distance.toFixed(1), v: target.speed.toFixed(1) })}</em>}
        {live.note && <em> · {note(live.note)}</em>}
      </div>
      <div className={banner.acts}>
        <button className={`btn ${styles.danger}`} onClick={() => link.send({ t: "follow_stop" })}>{t("follow.stop")}</button>
      </div>
    </div>
  );
}

/** Says how following ended, once. */
export function FollowEndToast() {
  const { t } = useI18n();
  const toast = useToast();
  const { state } = useRobot();
  const end = state?.follow_end;
  const shown = useRef<number | null>(null);
  useEffect(() => {
    if (!end || shown.current === end.at) return;
    if (shown.current !== null || Date.now() / 1000 - end.at < 3) toast(t(`follow.end.${end.reason}`), end.reason !== "stopped");
    shown.current = end.at;
  }, [end, t, toast]);
  return null;
}
