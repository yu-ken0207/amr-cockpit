import { useEffect, useState } from "react";
import { useI18n } from "../../i18n";
import { useFeature, useLink, useRobot } from "../../state/robot";
import type { DriveControls } from "../drive/useDriveKeys";
import { DriveSliders } from "../gauges/Gauges";
import { useMode } from "./mode";
import { netLine } from "./net";
import { StopButton, ToLook } from "./StopButton";
import { robotTurns, videoStats } from "../cameras/frames";
import styles from "./status.module.css";

export type PanelName = "talk" | "shelf" | "follow" | "cute" | "find" | "sentry" | "guard" | "guide" | "assistant" | null;

export const PAGES = ["home", "tasks", "records"] as const;
export type Page = (typeof PAGES)[number] | "drive";

interface Props {
  page: Page; // home, tasks and records (App.tsx), or driving by hand
  goTo: (p: Page) => void;
  panel: PanelName;
  setPanel: (p: PanelName) => void;
  tofOn: boolean;
  toggleTof: () => void;
  takePhoto: () => void;
  toggleLights: () => void;
  openHealth: () => void;
  openSettings: () => void;
  openConnect: () => void; // Settings > Robot
  signIn: () => void;
  drive: DriveControls;
  compact: boolean; // a phone or a narrow window, driving: the status and stop buttons stay, the rest goes in a menu
}

/** The top bar: status (it opens the health page) and, while someone holds it, who drives; the stop button always at
 *  the right end. At home, on the tasks and on the records, the way between them and to the settings; driving, only what is used
 *  while driving. On a phone, where only the driving view has it (Phone.tsx), all but
 *  the status and the stop button are in a menu. */
export function TopBar({ page, goTo, panel, setPanel, tofOn, toggleTof, takePhoto, toggleLights, openHealth, openSettings, openConnect, signIn, drive, compact }: Props) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [open]);
  const link = useLink();
  const { state, hello, connected, rtt, isOwner, canAct, mayRun } = useRobot();
  const hasTof = useFeature("depth_camera");
  const hasSpeech = useFeature("speech");
  const hasFrontLight = useFeature("lights_front");
  const hasBackLight = useFeature("lights_back");
  const hasLights = hasFrontLight || hasBackLight;
  const hasBattery = useFeature("battery");
  const owner = state?.teleop.owner;
  const camId = hello?.robot.capabilities.cameras[0]?.id ?? "";
  const now = performance.now(); // re-drawn with each state message: the newest frame's age as of now
  const net = netLine({
    connected, rtt, fps: videoStats.fps(camId, now) ?? (state && hello ? (state.fps[camId] ?? 0) : 0),
    frameMs: state?.frame_ms[camId], ageMs: videoStats.age(camId, robotTurns.serverTime(now) + (rtt ?? 0) / 2000),
    hasCamera: !!hello?.robot.capabilities.cameras.length,
  }, t);
  const battery = state?.status?.battery;
  const lightsOn = !!(state?.lights.front || state?.lights.back);
  const close = () => setOpen(false);
  const toggle = (p: Exclude<PanelName, null>) => { setPanel(panel === p ? null : p); close(); };

  const mode = useMode();

  const slowHere = compact && net.slow; // a phone has no room for a chip of its own: the status says it
  const status = (
    <button className={`chip glass ${styles.status}`} title={net.slow ? net.detail : t(connected ? "status.hint" : "status.hintLost")}
      onClick={() => { close(); openHealth(); }}>
      {!compact && <span className={styles.name}>{hello?.robot.name ?? t("app.title")}</span>}
      <span className={`${!connected ? styles.late : slowHere ? styles.bad : "dim"} ${styles.mode}`}>
        {!connected ? t("link.lost") : slowHere ? t("net.slowLink") : mode}
      </span>
      {hasBattery && (
        <span className={styles.battery}>
          <span className={styles.battShell}>
            <span className={styles.battFill} style={{
              width: `${battery ?? 0}%`,
              background: battery == null || battery > 40 ? "var(--go)" : battery > 20 ? "var(--warn)" : "var(--stop)",
            }} />
          </span>
          <span className="num">{battery == null ? "--" : battery}%</span>
        </span>
      )}
    </button>
  );
  const slow = net.slow && (
    <div className={`chip glass ${net.late ? styles.late : styles.bad}`} title={net.detail}>{net.text}</div>
  );
  // who drives: on a computer a button by the stop button, on a phone the first line of the menu
  const other = state?.teleop.owner_name ? t("owner.named", { name: state.teleop.owner_name }) : t("owner.other");
  const ownerButton = owner && (
    <button className={`chip glass ${isOwner ? "on" : ""} ${styles.keep}`} disabled={!isOwner} title={t("owner.hint")}
      onClick={() => link.send({ t: "drop" })}>
      {isOwner ? t("owner.you") : other}
    </button>
  );
  const ownerLine = owner && (
    <div className={styles.menuOwner}>
      <span>{isOwner ? t("owner.youNow") : other}</span>
      {isOwner && <button className="btn" onClick={() => { link.send({ t: "drop" }); close(); }}>{t("owner.letGo")}</button>}
    </div>
  );
  const lightsAndDepth = (
    <>
      {hasLights && (
        <button className={`chip glass ${lightsOn ? "on" : ""}`} title={t("chip.lights.hint")} aria-pressed={lightsOn}
          disabled={!canAct} onClick={toggleLights}>{t("chip.lights")}</button>
      )}
      {hasTof && <button className={`chip glass ${tofOn ? "on" : ""}`} title={t("chip.tof.hint")} aria-pressed={tofOn}
        onClick={toggleTof}>{t("chip.tof")}</button>}
    </>
  );
  const photoButton = mayRun && <button className="chip glass" title={t("chip.photo.hint")} onClick={() => { close(); takePhoto(); }}>{t("chip.photo")}</button>;
  const assistantAndTalk = (
    <>
      {(hello?.assistant || state?.assistant) && (
        <button className={`chip glass ${panel === "assistant" || state?.assistant?.state === "running" ? "on" : ""}`}
          title={t("chip.assistant.hint")} onClick={() => toggle("assistant")}>{t("chip.assistant")}</button>
      )}
      {hasSpeech && <button className={`chip glass ${panel === "talk" ? "on" : ""}`} title={t("chip.talk.hint")}
        onClick={() => toggle("talk")}>{t("chip.talk")}</button>}
    </>
  );
  // started without a config file: the simulated robot, and a way to the real one
  const connectButton = hello && !hello.configured && hello.user.role === "admin" && (
    <button className={`chip glass ${styles.connect}`} title={t("connect.banner.hint")} onClick={() => { close(); openConnect(); }}>
      {t("connect.banner")} ›
    </button>
  );
  // on a network that may only watch without signing in: the way to do more
  const signInButton = hello && !mayRun && !hello.user.signed_in && (
    <button className={`chip glass ${styles.keep} ${styles.connect}`} onClick={() => { close(); signIn(); }}>{t("login.submit")}</button>
  );
  // one of several robots: back to the page of all of them (fleet.py), at the cockpit's own address
  const fleetLink = hello?.fleet && (
    <a className={`chip glass ${styles.keep}`} href="../../" title={t("fleet.back.hint")}>{t(compact ? "fleet.title" : "fleet.back")}</a>
  );

  const settingsButton = (
    <button className={`chip glass ${styles.keep}`} onClick={() => { close(); openSettings(); }}>{t("menu.settings")}</button>
  );
  const menu = (
    <span className={styles.anchor}>
      <button className={`chip glass ${styles.opener} ${open ? "on" : ""}`} aria-expanded={open} onClick={() => setOpen(!open)}>{t("menu.label")}</button>
      {open && (
        <>
          <div className={styles.menuShade} onPointerDown={close} />
          <div className={`glass ${styles.menu}`}>
            {(connectButton || signInButton) && <div className={styles.menuChips}>{connectButton}{signInButton}</div>}
            {ownerLine}
            {slow}
            <div className={styles.menuChips}>{lightsAndDepth}{photoButton}{assistantAndTalk}</div>
            <DriveSliders drive={drive} />
          </div>
        </>
      )}
    </span>
  );

  // what is going on, where the tasks are
  const liveNow = state?.patrol ? t("chip.patrol.live") : state?.sentry ? t("chip.sentry.live") : state?.delivery ? t("chip.shelf.delivering")
    : state?.follow ? t("chip.follow.live") : state?.guide ? t("chip.guide.live") : state?.find ? t("chip.find.live")
      : state?.cute ? t("chip.cute") : state?.guard ? t("chip.guard.live") : null;
  const nav = (
    <nav className={styles.group}>
      {slow}
      {PAGES.map((p) => (
        <button key={p} className={`chip glass ${page === p ? "on" : ""}`} aria-current={page === p ? "page" : undefined}
          title={t(`nav.${p}.hint`)} onClick={() => goTo(p)}>
          {p === "tasks" && liveNow ? `${t("nav.tasks")} · ${liveNow}` : t(`nav.${p}`)}
          {p === "records" && <ToLook />}
        </button>
      ))}
      {settingsButton}
      <StopButton />
    </nav>
  );

  return (
    <div className={[styles.topbar, compact && styles.compact, open && styles.raised].filter(Boolean).join(" ")}>
      <div className={styles.group}>
        {page === "drive" && (
          <button className={`chip glass ${styles.keep}`} title={t("nav.home.hint")} aria-label={t("nav.home")} onClick={() => goTo("home")}>{compact ? "‹" : t("nav.back")}</button>
        )}
        {!compact && page !== "drive" && fleetLink}
        {status}
        {compact && <StopButton />}
        {!compact && ownerButton}
        {!compact && connectButton}
        {!compact && signInButton}
      </div>
      {compact ? (
        <div className={styles.group}>
          {menu}
        </div>
      ) : page !== "drive" ? nav : (
        <div className={styles.group}>
          {slow}
          {lightsAndDepth}
          {photoButton}
          {assistantAndTalk}
          <StopButton />
        </div>
      )}
    </div>
  );
}
