import { useEffect, useState, type ReactNode } from "react";
import { LANGS, useI18n, type Lang } from "../../i18n";
import { api } from "../../api/rest";
import { isCharging, useFeature, useLink, useRobot } from "../../state/robot";
import type { DriveControls } from "../drive/useDriveKeys";
import { DriveSliders } from "../gauges/Gauges";
import { setTransport, useTransport, type Transport } from "../cameras/transport";
import { usePatrol } from "../patrol/patrolState";
import styles from "./status.module.css";

export type PanelName = "talk" | "shelf" | "follow" | "cute" | "find" | "sentry" | null;

interface Props {
  panel: PanelName;
  setPanel: (p: PanelName) => void;
  tofOn: boolean;
  toggleTof: () => void;
  takePhoto: () => void;
  toggleLights: () => void;
  signedIn: boolean;
  openPatrol: () => void;
  openHealth: () => void;
  drive: DriveControls;
  compact: boolean; // a phone or a narrow window: the status and stop buttons stay, the rest goes in a menu
}

export function TopBar({ panel, setPanel, tofOn, toggleTof, takePhoto, toggleLights, signedIn, openPatrol, openHealth, drive, compact }: Props) {
  const [menu, setMenu] = useState(false);
  const transport = useTransport();
  useEffect(() => {
    if (!menu) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setMenu(false); };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [menu]);
  const { t, lang, setLang } = useI18n();
  const link = useLink();
  const { state, hello, connected, rtt, isOwner, canAct } = useRobot();
  const hasTof = useFeature("depth_camera");
  const hasShelves = useFeature("shelves");
  const hasSpeech = useFeature("speech");
  const hasFrontLight = useFeature("lights_front");
  const hasBackLight = useFeature("lights_back");
  const hasLights = hasFrontLight || hasBackLight;
  const hasBattery = useFeature("battery");
  const hasNavigation = useFeature("navigation");
  const hasMap = useFeature("map");
  const canPatrol = hasNavigation && hasMap;
  const canFollow = useFeature("follow");
  const canCute = useFeature("cute");
  const { unseen } = usePatrol();
  const owner = state?.teleop.owner;
  const camId = hello?.robot.capabilities.cameras[0]?.id ?? "";
  const fps = state && hello ? (state.fps[camId] ?? 0) : 0;
  // Video delay: how old frames are when they reach the server, plus the way here; the decode is not included.
  const age = state?.frame_ms[camId];
  const delay = age == null || rtt == null ? null : Math.round((age + rtt / 2) / 10) * 10;
  const slowNet = (delay != null && delay > 300) || (rtt != null && rtt > 200) ||
    (connected && !!hello?.robot.capabilities.cameras.length && fps < 5);
  const battery = state?.status?.battery;
  const lightsOn = !!(state?.lights.front || state?.lights.back);
  const toggle = (p: Exclude<PanelName, null>) => { setPanel(panel === p ? null : p); setMenu(false); };

  const mode = (() => {
    if (!state) return t("link.connecting");
    const tp = state.teleop, st = state.status;
    if (tp.retrace.active) return t("mode.retracing");
    if (state.follow) return t("mode.following");
    if (state.guide) return t("mode.guiding");
    if (state.delivery) return t(state.delivery.phase === "waiting" ? "mode.deliveryWaiting" : "mode.delivering");
    if (state.find) return t("mode.finding");
    if (state.sentry && state.sentry.phase !== "paused") return t("mode.sentry", { phase: t(`sentry.phase.${state.sentry.phase}`) });
    if (state.cute?.state === "playing") return t("mode.cute");
    if (tp.sent[0] || tp.sent[1]) return t("mode.driving");
    if (st?.shelf && (st.command || state.shelf_move)) return t("mode.movingShelf");
    if (state.shelf_move) return t("mode.fetchingShelf");
    if (st?.command) return t("mode.navigating");
    if (st?.shelf) return t("mode.carrying");
    if (isCharging(st?.power)) return t("mode.charging");
    return t("mode.idle");
  })();

  const net = (
    <div className={`chip glass num ${slowNet ? styles.bad : ""}`} title={t("net.hint", { rtt: rtt == null ? "--" : `${rtt} ms` })}>
      {t("net.label", { delay: delay == null ? "--" : `${delay} ms`, fps })}
    </div>
  );
  const actions = (
    <>
      {hasLights && (
        <button className={`chip glass ${lightsOn ? "on" : ""}`} title={t("chip.lights.hint")} aria-pressed={lightsOn}
          disabled={!canAct} onClick={toggleLights}>{t("chip.lights")}</button>
      )}
      {hasTof && <button className={`chip glass ${tofOn ? "on" : ""}`} title={t("chip.tof.hint")} onClick={toggleTof}>{t("chip.tof")}</button>}
      {hasShelves && (
        <button className={`chip glass ${panel === "shelf" || state?.delivery ? "on" : ""}`} onClick={() => toggle("shelf")}>
          {t(state?.delivery ? "chip.shelf.delivering" : "chip.shelf")}
        </button>
      )}
      {hasSpeech && <button className={`chip glass ${panel === "talk" ? "on" : ""}`} onClick={() => toggle("talk")}>{t("chip.talk")}</button>}
      <button className="chip glass" title={t("chip.photo.hint")} onClick={takePhoto}>{t("chip.photo")}</button>
      {canFollow && (
        <button className={`chip glass ${panel === "follow" || state?.follow || state?.guide ? "on" : ""}`}
          title={t("chip.follow.hint")} onClick={() => toggle("follow")}>
          {t(state?.follow ? "chip.follow.live" : state?.guide ? "chip.guide.live" : "chip.follow")}
        </button>
      )}
      {canCute && (
        <button className={`chip glass ${panel === "cute" || state?.cute ? "on" : ""}`} title={t("chip.cute.hint")}
          onClick={() => toggle("cute")}>{t("chip.cute")}</button>
      )}
      {canPatrol && (
        <button className={`chip glass ${panel === "find" || state?.find ? "on" : ""}`} title={t("chip.find.hint")}
          onClick={() => toggle("find")}>{t(state?.find ? "chip.find.live" : "chip.find")}</button>
      )}
      {canPatrol && (
        <button className={`chip glass ${panel === "sentry" || state?.sentry ? "on" : ""}`} title={t("chip.sentry.hint")}
          onClick={() => toggle("sentry")}>{t(state?.sentry ? "chip.sentry.live" : "chip.sentry")}</button>
      )}
      {canPatrol && (
        <button className={`chip glass ${state?.patrol ? "on" : ""}`} title={t("chip.patrol.hint")}
          onClick={() => { setMenu(false); openPatrol(); }}>
          {t(state?.patrol ? "chip.patrol.live" : "chip.patrol")}{unseen && <span className={styles.alertDot} />}
        </button>
      )}
      <button className="chip glass" title={t("chip.health.hint")} onClick={() => { setMenu(false); openHealth(); }}>
        {t("chip.health")}
      </button>
      {hasBattery && (
        <div className="chip glass">
          <span className={styles.battShell}>
            <span className={styles.battFill} style={{
              width: `${battery ?? 0}%`,
              background: battery == null || battery > 40 ? "var(--go)" : battery > 20 ? "var(--warn)" : "var(--stop)",
            }} />
          </span>
          <span className="num">{battery == null ? "--" : battery}%</span>
          {isCharging(state?.status?.power) && <span className="dim">{t("battery.charging")}</span>}
        </div>
      )}
    </>
  );
  // what is set once and left: in the menu on every screen
  const settings = (
    <>
      {hello?.webrtc && (
        <select className={`chip glass ${styles.lang}`} value={transport} aria-label={t("video.label")} title={t("video.hint")}
          onChange={(e) => setTransport(e.target.value as Transport)}>
          <option value="mjpeg">{t("video.mjpeg")}</option>
          <option value="webrtc">{t("video.webrtc")}</option>
        </select>
      )}
      <select className={`chip glass ${styles.lang}`} value={lang} aria-label={t("lang.label")}
        onChange={(e) => setLang(e.target.value as Lang)}>
        {LANGS.map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}
      </select>
      {signedIn && (
        <button className="chip glass" onClick={() => { void api.logout().then(() => location.reload()); }}>{t("logout")}</button>
      )}
    </>
  );
  const more = (inside: ReactNode) => (
    <>
      <button className={`chip glass ${styles.moreButton} ${menu ? "on" : ""}`} aria-expanded={menu} aria-label={t("menu.more")}
        onClick={() => setMenu(!menu)}>⋯{compact && unseen && <span className={styles.alertDot} />}</button>
      {menu && (
        <>
          <div className={styles.menuShade} onPointerDown={() => setMenu(false)} />
          <div className={`glass ${styles.menu}`}>{inside}</div>
        </>
      )}
    </>
  );

  return (
    <div className={[styles.topbar, compact && styles.compact, menu && styles.raised].filter(Boolean).join(" ")}>
      <div className={styles.group}>
        <div className={`chip glass ${styles.status}`}>
          <span className={`${styles.dot} ${connected ? styles.ok : ""}`} />
          {!compact && (hello?.robot.name ?? t("app.title"))} <span className="dim">{connected ? mode : t("link.lost")}</span>
        </div>
        {connected && !state?.estop && (
          <button className={`chip ${styles.estopButton}`} title={t("estop.buttonHint")} onClick={() => link.send({ t: "estop" })}>
            {t("estop.button")}
          </button>
        )}
        <button className={`chip glass ${isOwner ? "on" : ""}`} disabled={!!owner && !isOwner} title={t("owner.hint")}
          onClick={() => link.send({ t: isOwner ? "drop" : "take" })}>
          {t(isOwner ? "owner.you" : owner ? "owner.other" : "owner.take")}
        </button>
      </div>
      {compact ? (
        <div className={styles.group}>
          {slowNet && net}
          {more(<>
            {net}
            <div className={styles.menuChips}>{actions}</div>
            <DriveSliders drive={drive} />
            <div className={styles.menuChips}>{settings}</div>
          </>)}
        </div>
      ) : (
        <div className={styles.group}>{net}{actions}{more(<div className={styles.menuChips}>{settings}</div>)}</div>
      )}
    </div>
  );
}
