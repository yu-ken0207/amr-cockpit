import { useEffect, useState, type ReactNode } from "react";
import { useI18n, type UiKey } from "../../i18n";
import { isCharging, useFeature, useLink, useRobot } from "../../state/robot";
import type { DriveControls } from "../drive/useDriveKeys";
import { DriveSliders } from "../gauges/Gauges";
import { usePatrol } from "../patrol/patrolState";
import { netLine } from "./net";
import { robotTurns, videoStats } from "../cameras/frames";
import styles from "./status.module.css";

export type PanelName = "talk" | "shelf" | "follow" | "cute" | "find" | "sentry" | "guard" | "assistant" | null;
type Task = { panel: Exclude<PanelName, null>; name: UiKey; live: UiKey | null; hint: UiKey };

export type Page = "home" | "drive";

interface Props {
  page: Page; // the home screen (HomePage.tsx), or driving by hand
  goTo: (p: Page) => void;
  openRecords: () => void; // the patrols' records
  panel: PanelName;
  setPanel: (p: PanelName) => void;
  tofOn: boolean;
  toggleTof: () => void;
  takePhoto: () => void;
  toggleLights: () => void;
  openPatrol: () => void;
  openHealth: () => void;
  openIncidents: () => void;
  openSettings: () => void;
  openConnect: () => void; // Settings > Robot
  openPhotos: () => void;
  openDrives: () => void;
  signIn: () => void;
  drive: DriveControls;
  compact: boolean; // a phone or a narrow window: the status and stop buttons stay, the rest goes in a menu
}

/** The top bar: status (it opens the health page) and, while someone holds it, who drives; the stop button always at
 *  the right end. On the home screen the way to the tasks, the records and the settings; driving, only what is used
 *  while driving. On a phone all but the status and the stop button are in a menu. */
export function TopBar({ page, goTo, openRecords, panel, setPanel, tofOn, toggleTof, takePhoto, toggleLights, openPatrol, openHealth, openIncidents,
  openSettings, openConnect, openPhotos, openDrives, signIn, drive, compact }: Props) {
  const { t } = useI18n();
  const [open, setOpen] = useState<"menu" | "tasks" | "records" | null>(null);
  const [menuPage, setMenuPage] = useState<"main" | "tasks">("main");
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(null); };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [open]);
  useEffect(() => { if (open !== "menu") setMenuPage("main"); }, [open]);
  const link = useLink();
  const { state, hello, connected, rtt, isOwner, canAct, mayRun } = useRobot();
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
  const now = performance.now(); // re-drawn with each state message: the newest frame's age as of now
  const net = netLine({
    connected, rtt, fps: videoStats.fps(camId, now) ?? (state && hello ? (state.fps[camId] ?? 0) : 0),
    frameMs: state?.frame_ms[camId], ageMs: videoStats.age(camId, robotTurns.serverTime(now) + (rtt ?? 0) / 2000),
    hasCamera: !!hello?.robot.capabilities.cameras.length,
  }, t);
  const battery = state?.status?.battery;
  const lightsOn = !!(state?.lights.front || state?.lights.back);
  const close = () => setOpen(null);
  const toggle = (p: Exclude<PanelName, null>) => { setPanel(panel === p ? null : p); close(); };

  const mode = (() => {
    if (!state) return t("link.connecting");
    const tp = state.teleop, st = state.status;
    if (state.assistant?.state === "running") return t("mode.assistant");
    if (state.guard) return t("mode.guard");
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

  // the tasks that are not used every day: one menu
  const tasks: Task[] = [
    ...(hasShelves ? [{ panel: "shelf", name: "chip.shelf", live: state?.delivery ? "chip.shelf.delivering" : null, hint: "chip.shelf.hint" } as const] : []),
    ...(canFollow ? [{ panel: "follow", name: "chip.follow", hint: "chip.follow.hint",
      live: state?.follow ? "chip.follow.live" : state?.guide ? "chip.guide.live" : null } as const] : []),
    ...(canPatrol ? [{ panel: "find", name: "chip.find", live: state?.find ? "chip.find.live" : null, hint: "chip.find.hint" } as const] : []),
    ...(canCute ? [{ panel: "cute", name: "chip.cute", live: state?.cute ? "chip.cute" : null, hint: "chip.cute.hint" } as const] : []),
    ...(canPatrol ? [{ panel: "guard", name: "chip.guard", live: state?.guard ? "chip.guard.live" : null, hint: "chip.guard.hint" } as const] : []),
  ];
  const liveTask = tasks.find((k) => k.live);
  const taskOpen = tasks.some((k) => k.panel === panel);
  const taskRows = (
    <div className={styles.menuList}>
      {tasks.map((k) => (
        <button key={k.panel} className={`${styles.menuRow} ${panel === k.panel || k.live ? styles.rowOn : ""}`}
          onClick={() => toggle(k.panel)}>
          <b>{t(k.live ?? k.name)}</b><span className="dim">{t(k.hint)}</span>
        </button>
      ))}
    </div>
  );

  const slowHere = compact && net.slow; // a phone has no room for a chip of its own: the status says it
  const status = (
    <button className={`chip glass ${styles.status}`} title={net.slow ? net.detail : t(connected ? "status.hint" : "status.hintLost")}
      onClick={() => { close(); openHealth(); }}>
      <span className={`${styles.dot} ${connected ? (slowHere ? styles.slowDot : styles.ok) : ""}`} />
      {!compact && <span className={styles.name}>{hello?.robot.name ?? t("app.title")}</span>}
      <span className={`${slowHere ? styles.bad : "dim"} ${styles.mode}`}>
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
  const tools = (
    <>
      {lightsAndDepth}
      {photoButton}
      <button className="chip glass" title={t("chip.photos.hint")} onClick={() => { close(); openPhotos(); }}>{t("chip.photos")}</button>
      <button className="chip glass" title={t(state?.drive ? "chip.drives.rec" : "chip.drives.hint")} onClick={() => { close(); openDrives(); }}>
        {state?.drive && <span className={styles.recDot} aria-label={t("chip.drives.rec")} />}{t("chip.drives")}
      </button>
      {assistantAndTalk}
    </>
  );
  const patrolAndSentry = canPatrol && (
    <>
      <button className={`chip glass ${state?.patrol ? "on" : ""}`} title={t("chip.patrol.hint")}
        onClick={() => { close(); openPatrol(); }}>
        {t(state?.patrol ? "chip.patrol.live" : "chip.patrol")}{unseen && <span className={styles.alertDot} />}
      </button>
      <button className={`chip glass ${panel === "sentry" || state?.sentry ? "on" : ""}`} title={t("chip.sentry.hint")}
        onClick={() => toggle("sentry")}>{t(state?.sentry ? "chip.sentry.live" : "chip.sentry")}</button>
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
  const popover = (which: "menu" | "tasks" | "records", button: ReactNode, inside: ReactNode) => (
    <span className={styles.anchor}>
      {button}
      {open === which && (
        <>
          <div className={styles.menuShade} onPointerDown={close} />
          <div className={`glass ${styles.menu}`}>{inside}</div>
        </>
      )}
    </span>
  );
  const menuButton = (
    <button className={`chip glass ${styles.opener} ${open === "menu" ? "on" : ""}`} aria-expanded={open === "menu"}
      onClick={() => setOpen(open === "menu" ? null : "menu")}>
      {t("menu.label")}{unseen && <span className={styles.alertDot} />}
    </button>
  );
  const phoneMenu = menuPage === "tasks" ? (
    <>
      <button className={styles.menuBack} onClick={() => setMenuPage("main")}>‹ {t("menu.back")}</button>
      {taskRows}
    </>
  ) : (
    <>
      {(connectButton || signInButton || fleetLink) && <div className={styles.menuChips}>{fleetLink}{connectButton}{signInButton}</div>}
      {ownerLine}
      {slow}
      <div className={styles.menuChips}>{tools}</div>
      <div className={styles.menuChips}>
        {patrolAndSentry}
        {tasks.length > 0 && (
          <button className={`chip glass ${taskOpen || liveTask ? "on" : ""}`} onClick={() => setMenuPage("tasks")}>
            {liveTask ? t(liveTask.live!) : t("chip.moreTasks")} ›
          </button>
        )}
      </div>
      <DriveSliders drive={drive} />
      <div className={styles.menuList}>
        <button className={styles.menuRow} onClick={() => { close(); openIncidents(); }}>
          <b>{t("incident.title")} ›</b>
          {(state?.incidents?.open ?? 0) > 0 && <span className="dim">{t("incident.banner", { n: state?.incidents?.open ?? 0 })}</span>}
        </button>
        <button className={styles.menuRow} onClick={() => { close(); openSettings(); }}><b>{t("menu.settings")} ›</b></button>
      </div>
    </>
  );

  const stopButton = connected && !state?.estop && (
    <button className={`chip ${styles.estopButton} ${styles.keep}`} title={t("estop.buttonHint")} data-tip="estop"
      onClick={() => link.send({ t: "estop" })}>
      {t("estop.button")}
    </button>
  );
  const row = (name: string, hint: string, on: boolean, run: () => void) => (
    <button key={name} className={`${styles.menuRow} ${on ? styles.rowOn : ""}`} onClick={() => { close(); run(); }}>
      <b>{name}</b><span className="dim">{hint}</span>
    </button>
  );
  const opener = (which: "tasks" | "records", on: boolean, label: ReactNode, hint: string) => (
    <button className={`chip glass ${styles.opener} ${on || open === which ? "on" : ""}`} aria-expanded={open === which} title={hint}
      onClick={() => setOpen(open === which ? null : which)}>{label} ▾</button>
  );
  const liveNow = state?.patrol ? t("chip.patrol.live") : state?.sentry ? t("chip.sentry.live") : liveTask ? t(liveTask.live!) : null;
  const openIncidentsN = state?.incidents?.open ?? 0;
  const nav = (
    <nav className={styles.group}>
      {slow}
      <button className="chip glass on" aria-current="page" title={t("nav.home.hint")}>{t("nav.home")}</button>
      {(canPatrol || tasks.length > 0) && popover("tasks", opener("tasks", !!liveNow, liveNow ?? t("nav.tasks"), t("nav.tasks.hint")), (
        <>
          {canPatrol && (
            <div className={styles.menuList}>
              {row(t(state?.patrol ? "chip.patrol.live" : "chip.patrol"), t("chip.patrol.hint"), !!state?.patrol, openPatrol)}
              {row(t(state?.sentry ? "chip.sentry.live" : "chip.sentry"), t("chip.sentry.hint"), !!state?.sentry, () => toggle("sentry"))}
            </div>
          )}
          {taskRows}
          {hasSpeech && <div className={styles.menuList}>{row(t("chip.talk"), t("chip.talk.hint"), panel === "talk", () => toggle("talk"))}</div>}
        </>
      ))}
      {popover("records", opener("records", false, <>{t("nav.records")}{(unseen || openIncidentsN > 0) && <span className={styles.alertDot} />}</>, t("nav.records.hint")), (
        <div className={styles.menuList}>
          {row(t("incident.title"), t(openIncidentsN ? "incident.banner" : "nav.incidents.hint", { n: openIncidentsN }), openIncidentsN > 0, openIncidents)}
          {canPatrol && row(t("nav.patrolRecords"), t("nav.patrolRecords.hint"), unseen, openRecords)}
          {row(t("chip.photos"), t("chip.photos.hint"), false, openPhotos)}
          {row(t("chip.drives"), t("chip.drives.hint"), !!state?.drive, openDrives)}
        </div>
      ))}
      {settingsButton}
      {stopButton}
    </nav>
  );

  return (
    <div className={[styles.topbar, compact && styles.compact, open && styles.raised].filter(Boolean).join(" ")}>
      <div className={styles.group}>
        {!compact && page === "drive" && <button className={`chip glass ${styles.keep}`} title={t("nav.home.hint")} onClick={() => goTo("home")}>{t("nav.back")}</button>}
        {!compact && page === "home" && fleetLink}
        {status}
        {compact && stopButton}
        {!compact && ownerButton}
        {!compact && connectButton}
        {!compact && signInButton}
      </div>
      {compact ? (
        <div className={styles.group}>
          {popover("menu", menuButton, phoneMenu)}
        </div>
      ) : page === "home" ? nav : (
        <div className={styles.group}>
          {slow}
          {lightsAndDepth}
          {photoButton}
          {assistantAndTalk}
          {stopButton}
        </div>
      )}
    </div>
  );
}
