import { useEffect, useRef, useState } from "react";
import type { CuteLive, CuteSettings } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { useFeature, useLink, useRobot } from "../../state/robot";
import { Panel } from "../../ui/Panel";
import { useToast } from "../../ui/Toast";
import styles from "../follow/follow.module.css";
import banner from "../patrol/patrol.module.css";

type NumberKey = "max_range_m" | "cone_deg" | "crouch_height_m" | "claps" | "window_s" | "hold_s" | "approach_m" | "speed" |
  "tilt_deg" | "wag_deg" | "wags" | "wag_period_s" | "linger_s" | "cooldown_s";
type SwitchKey = "approach" | "lights" | "speak" | "from_dock";
const NUMBERS: Record<NumberKey, { min: number; max: number; step: number; unit: string }> = {
  max_range_m: { min: 0.8, max: 5, step: 0.1, unit: "m" },
  cone_deg: { min: 10, max: 60, step: 5, unit: "°" },
  crouch_height_m: { min: 0.6, max: 1.6, step: 0.05, unit: "m" },
  claps: { min: 2, max: 12, step: 1, unit: "" },
  window_s: { min: 1, max: 8, step: 0.5, unit: "s" },
  hold_s: { min: 0, max: 5, step: 0.1, unit: "s" },
  approach_m: { min: 0.4, max: 2, step: 0.05, unit: "m" },
  speed: { min: 0.05, max: 0.4, step: 0.05, unit: "m/s" },
  tilt_deg: { min: 0, max: 30, step: 1, unit: "°" },
  wag_deg: { min: 0, max: 25, step: 1, unit: "°" },
  wags: { min: 0, max: 8, step: 1, unit: "" },
  wag_period_s: { min: 0.8, max: 4, step: 0.1, unit: "s" },
  linger_s: { min: 0, max: 20, step: 0.5, unit: "s" },
  cooldown_s: { min: 3, max: 600, step: 1, unit: "s" },
};
const SAVE_MS = 400;

function dot(live: CuteLive | null | undefined): string {
  const tone = !live ? "" : live.state === "playing" ? styles.go : styles.warn;
  return `${styles.dot ?? ""} ${tone ?? ""}`;
}

/** What the cute mode sees of the person in front: how far, how high, how many claps. */
function personLine(t: ReturnType<typeof useI18n>["t"], live: CuteLive | null | undefined): string | null {
  const p = live?.person;
  if (!p) return null;
  return t("cute.person", {
    d: p.distance.toFixed(1),
    h: p.height == null ? "?" : p.height.toFixed(2),
    pose: t(p.crouched ? "cute.crouched" : "cute.standing"),
    n: p.claps,
  });
}

/** Cute mode: whether it watches for someone calling it like a dog, what it sees, and how it answers. */
export function CutePanel() {
  const { t, note } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { state, hello, canAct } = useRobot();
  const hasSpeech = useFeature("speech");
  const hasFront = useFeature("lights_front"), hasBack = useFeature("lights_back");
  const hasLights = hasFront || hasBack;
  const [s, setS] = useState<CuteSettings | null>(null);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => { void api.cuteSettings().then((v) => v && setS(v)); }, []);
  const pending = useRef<typeof s>(null);
  // closing the panel saves what is not saved yet (it waited {SAVE_MS} ms for more changes)
  useEffect(() => () => {
    window.clearTimeout(timer.current);
    if (pending.current) void api.saveCuteSettings(pending.current);
  }, []);
  const change = (next: CuteSettings) => {
    setS(next);
    pending.current = next;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      pending.current = null;
      void api.saveCuteSettings(next).then((saved) => { if (!saved) toast(t("follow.saveFailed"), true); });
    }, SAVE_MS);
  };
  const live = state?.cute ?? null;
  const top = hello?.robot.capabilities.max_linear;

  const number = (k: NumberKey) => {
    const n = NUMBERS[k], max = k === "speed" && top ? Math.min(n.max, top) : n.max;
    return (
      <div className={styles.row} key={k}>
        <div className={styles.main}>
          <div className={styles.name}>{t(`cute.set.${k}` as UiKey)}</div>
          <div className={styles.sub}>{t(`cute.set.${k}.hint` as UiKey)}</div>
        </div>
        <input className="field" type="number" style={{ width: 70 }} aria-label={t(`cute.set.${k}` as UiKey)}
          min={n.min} max={max} step={n.step} value={s ? s[k] : ""}
          onChange={(e) => {
            const v = Number(e.target.value);
            if (s && Number.isFinite(v)) change({ ...s, [k]: Math.min(max, Math.max(n.min, v)) });
          }} />
        <span className={styles.unit}>{n.unit}</span>
      </div>
    );
  };
  const toggle = (k: SwitchKey | "enabled") => (
    <div className={styles.row} key={k}>
      <div className={styles.main}>
        <div className={styles.name}>{t(`cute.set.${k}` as UiKey)}</div>
        <div className={styles.sub}>{t(`cute.set.${k}.hint` as UiKey)}</div>
      </div>
      <button className={`${styles.switch} ${s?.[k] ? styles.on : ""}`} role="switch" aria-checked={!!s?.[k]}
        aria-label={t(`cute.set.${k}` as UiKey)} disabled={!s} onClick={() => s && change({ ...s, [k]: !s[k] })} />
    </div>
  );
  const line = personLine(t, live);
  return (
    <Panel title={t("cute.title")}>
      <div className={styles.scroll}>
        <div className={styles.card}>{toggle("enabled")}</div>
        <div className={styles.status} role="status">
          <div className={styles.phase}>
            <span className={dot(live)} />
            {live?.state === "playing" ? t(`cute.step.${live.step ?? "notice"}`) : live ? t("cute.watching") : t("cute.off")}
          </div>
          {line && <div className={styles.line}>{line}</div>}
          {live?.note && <div className={styles.line}>{note(live.note)}</div>}
          {live?.last && <div className={styles.line}>{t("cute.last", { at: new Date(live.last * 1000).toLocaleTimeString() })}</div>}
          {!live?.person && <div className={styles.hint}>{t("cute.howTo")}</div>}
        </div>
        <div className={styles.acts}>
          {live?.state === "playing" ? (
            <button className={`btn ${styles.danger}`} onClick={() => link.send({ t: "cute_stop" })}>{t("cute.stop")}</button>
          ) : (
            <button className="btn" disabled={!canAct} onClick={() => {
              if (!link.act({ t: "cute_try" })) toast(t("toast.someoneElse"), true);
            }}>{t("cute.try")}</button>
          )}
        </div>

        <div className={styles.secHead}>{t("cute.sec.call")}</div>
        <div className={styles.card}>
          {(["max_range_m", "cone_deg", "crouch_height_m", "claps", "window_s", "hold_s"] as const).map(number)}
        </div>
        <div className={styles.secHead}>{t("cute.sec.answer")}</div>
        <div className={styles.card}>
          {toggle("approach")}
          {(["approach_m", "speed", "tilt_deg", "wag_deg", "wags", "wag_period_s", "linger_s"] as const).map(number)}
        </div>
        <div className={styles.secHead}>{t("cute.sec.more")}</div>
        <div className={styles.card}>
          {hasLights && toggle("lights")}
          {hasSpeech && toggle("speak")}
          {hasSpeech && (
            <div className={styles.row}>
              <div className={styles.main}>
                <div className={styles.name}>{t("cute.set.bark")}</div>
                <div className={styles.sub}>{t("cute.set.bark.hint")}</div>
              </div>
              <input className="field" style={{ width: 110 }} maxLength={40} aria-label={t("cute.set.bark")}
                value={s?.bark ?? ""} onChange={(e) => s && change({ ...s, bark: e.target.value })} />
            </div>
          )}
          {number("cooldown_s")}
          {toggle("from_dock")}
        </div>
      </div>
    </Panel>
  );
}

/** While it greets someone: which part of the greeting it is in, and a way to stop. */
export function CuteBanner() {
  const { t } = useI18n();
  const link = useLink();
  const { state } = useRobot();
  const live = state?.cute;
  if (live?.state !== "playing") return null;
  return (
    <div className={`glass ${banner.banner}`} role="status">
      <div className={banner.bannerHead}><span className={dot(live)} />{t("cute.banner")}</div>
      <div className={banner.nowLine}>{t(`cute.step.${live.step ?? "notice"}`)}</div>
      <div className={banner.acts}>
        <button className={`btn ${styles.danger}`} onClick={() => link.send({ t: "cute_stop" })}>{t("cute.stop")}</button>
      </div>
    </div>
  );
}

export { personLine };
