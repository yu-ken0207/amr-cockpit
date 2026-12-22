import { useEffect, useRef, useState } from "react";
import type { GuideLive, GuideSettings } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { useMapState } from "../map/mapState";
import { ThisTime } from "../status/ThisTime";
import { useFeature, useLink, useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import banner from "../patrol/patrol.module.css";
import styles from "./follow.module.css";

type NumberKey = "lead_m" | "wait_m" | "lost_after_s" | "give_up_s" | "start_range_m" | "start_cone_deg";
type SwitchKey = "search" | "same_person" | "speak";
const NUMBERS: Record<NumberKey, { min: number; max: number; step: number; unit: string }> = {
  lead_m: { min: 0.8, max: 3, step: 0.1, unit: "m" },
  wait_m: { min: 1.5, max: 6, step: 0.1, unit: "m" },
  lost_after_s: { min: 1, max: 20, step: 0.5, unit: "s" },
  give_up_s: { min: 10, max: 600, step: 10, unit: "s" },
  start_range_m: { min: 0.8, max: 6, step: 0.1, unit: "m" },
  start_cone_deg: { min: 5, max: 60, step: 5, unit: "°" },
};
const SAVE_MS = 400;
const PIN = "pin:";

function dot(live: GuideLive | null | undefined): string {
  const tone = !live ? "" : live.phase === "leading" ? styles.go : styles.warn;
  return `${styles.dot ?? ""} ${tone ?? ""}`;
}

/** Show the person in front the way: where to, start and stop, how far behind they are, and how it guides. */
export function GuidePane() {
  const { t, lang } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { state, canAct } = useRobot();
  const { locations } = useStatic();
  const ms = useMapState();
  const hasSpeech = useFeature("speech");
  const [s, setS] = useState<GuideSettings | null>(null);
  const [dest, setDest] = useState("");
  const timer = useRef<number | undefined>(undefined);
  const pending = useRef<GuideSettings | null>(null);
  useEffect(() => { void api.guideSettings().then((v) => v && setS(v)); }, []);
  useEffect(() => () => { // closing the panel saves what is not saved yet
    window.clearTimeout(timer.current);
    if (pending.current) void api.saveGuideSettings(pending.current);
  }, []);
  const places = locations.filter((l) => l.id !== "home" && !l.id.endsWith("_home"));
  useEffect(() => { if (!dest && places[0]) setDest(places[0].id); }, [places, dest]);

  const change = (next: GuideSettings) => {
    setS(next);
    pending.current = next;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      pending.current = null;
      void api.saveGuideSettings(next).then((saved) => { if (!saved) toast(t("follow.saveFailed"), true); });
    }, SAVE_MS);
  };
  const live = state?.guide ?? null;
  const target = live?.target;

  const start = () => {
    const pin = ms.pin;
    const msg = dest === PIN && pin
      ? { t: "guide_start" as const, place: null, x: pin[0], y: pin[1], name: "", lang, change: null }
      : { t: "guide_start" as const, place: dest, x: null, y: null, name: "", lang, change: null };
    if (!link.act(msg)) toast(t("toast.someoneElse"), true);
  };

  const number = (k: NumberKey) => {
    const n = NUMBERS[k];
    return (
      <div className={styles.row} key={k}>
        <div className={styles.main}>
          <div className={styles.name}>{t(`guide.set.${k}` as UiKey)}</div>
          <div className={styles.sub}>{t(`guide.set.${k}.hint` as UiKey)}</div>
        </div>
        <input className="field" type="number" style={{ width: 70 }} aria-label={t(`guide.set.${k}` as UiKey)}
          min={n.min} max={n.max} step={n.step} value={s ? s[k] : ""}
          onChange={(e) => {
            const v = Number(e.target.value);
            if (s && Number.isFinite(v)) change({ ...s, [k]: Math.min(n.max, Math.max(n.min, v)) });
          }} />
        <span className={styles.unit}>{n.unit}</span>
      </div>
    );
  };
  const toggle = (k: SwitchKey) => (
    <div className={styles.row} key={k}>
      <div className={styles.main}>
        <div className={styles.name}>{t(`guide.set.${k}` as UiKey)}</div>
        <div className={styles.sub}>{t(`guide.set.${k}.hint` as UiKey)}</div>
      </div>
      <button className={`${styles.switch} ${s?.[k] ? styles.on : ""}`} role="switch" aria-checked={!!s?.[k]}
        aria-label={t(`guide.set.${k}` as UiKey)} disabled={!s} onClick={() => s && change({ ...s, [k]: !s[k] })} />
    </div>
  );

  return (
    <>
      <div className={styles.card}>
        <div className={styles.row}>
          <div className={styles.main}><div className={styles.name}>{t("guide.to")}</div></div>
          <select className="field" style={{ maxWidth: 180 }} value={dest} aria-label={t("guide.to")}
            disabled={!!live} onChange={(e) => setDest(e.target.value)}>
            {places.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
            {ms.pin && <option value={PIN}>{t("guide.pin")}</option>}
          </select>
        </div>
      </div>
      <div className={styles.status} role="status">
        <div className={styles.phase}>
          <span className={dot(live)} />
          {live ? t(`guide.phase.${live.phase}`) : t("guide.idle")}
        </div>
        {live && (
          <div className={styles.line}>
            {target ? t("guide.behind", { d: target.distance.toFixed(1) }) : t("guide.unseen")}
            {live.left_m != null && ` · ${t("guide.left", { d: live.left_m.toFixed(1) })}`}
          </div>
        )}
        {live && <ThisTime changed={live.changed} className={styles.hint} />}
        {!live && <div className={styles.hint}>{t("guide.howTo")}</div>}
      </div>
      <div className={styles.acts}>
        {live ? (
          <button className={`btn ${styles.danger}`} onClick={() => link.send({ t: "guide_stop" })}>{t("guide.stop")}</button>
        ) : (
          <button className="btn primary" disabled={!canAct || !dest || (dest === PIN && !ms.pin)} onClick={start}>
            {t("guide.start")}
          </button>
        )}
      </div>

      <div className={styles.secHead}>{t("guide.sec.keep")}</div>
      <div className={styles.card}>
        {(["lead_m", "wait_m", "lost_after_s", "give_up_s"] as const).map(number)}
        {toggle("search")}
      </div>
      <div className={styles.secHead}>{t("guide.sec.who")}</div>
      <div className={styles.card}>
        {(["start_range_m", "start_cone_deg"] as const).map(number)}
        {toggle("same_person")}
      </div>
      <div className={styles.secHead}>{t("guide.sec.after")}</div>
      <div className={styles.card}>
        <div className={styles.row}>
          <div className={styles.main}>
            <div className={styles.name}>{t("guide.set.after")}</div>
            <div className={styles.sub}>{t("guide.set.after.hint")}</div>
          </div>
          <select className="field" style={{ maxWidth: 150 }} value={s?.after ?? "start"} disabled={!s}
            aria-label={t("guide.set.after")}
            onChange={(e) => s && change({ ...s, after: e.target.value as GuideSettings["after"] })}>
            {(["start", "home", "stay"] as const).map((a) => <option key={a} value={a}>{t(`guide.after.${a}`)}</option>)}
          </select>
        </div>
        {hasSpeech && toggle("speak")}
      </div>
    </>
  );
}

/** While it shows someone the way: where it is going, how far behind they are, and a way to stop. */
export function GuideBanner() {
  const { t, note } = useI18n();
  const link = useLink();
  const { state } = useRobot();
  const live = state?.guide;
  if (!live) return null;
  const target = live.target;
  return (
    <div className={`glass ${banner.banner}`} role="status">
      <div className={banner.bannerHead}><span className={dot(live)} />{t("guide.banner", { name: live.to_name || t("guide.pin") })}</div>
      <div className={banner.nowLine}>
        {t(`guide.phase.${live.phase}`)}
        <em> · {target ? t("guide.behind", { d: target.distance.toFixed(1) }) : t("guide.unseen")}</em>
        {live.note && <em> · {note(live.note)}</em>}
      </div>
      <div className={banner.acts}>
        <button className={`btn ${styles.danger}`} onClick={() => link.send({ t: "guide_stop" })}>{t("guide.stop")}</button>
      </div>
    </div>
  );
}

/** Says how showing the way ended, once. */
export function GuideEndToast() {
  const { t } = useI18n();
  const toast = useToast();
  const { state } = useRobot();
  const end = state?.guide_end;
  const shown = useRef<number | null>(null);
  useEffect(() => {
    if (!end || shown.current === end.at) return;
    if (shown.current !== null || Date.now() / 1000 - end.at < 3) {
      toast(t(`guide.end.${end.reason}`), !["arrived", "stopped"].includes(end.reason));
    }
    shown.current = end.at;
  }, [end, t, toast]);
  return null;
}
