import { mdiChevronLeft, mdiCogOutline, mdiLogin, mdiMenu } from "@mdi/js";
import { useEffect, useRef, useState, type PointerEvent, type ReactNode } from "react";
import { useI18n } from "../../i18n";
import { useCaps, useFeature, useLink, useRobot, useStatic } from "../../state/robot";
import { CameraView } from "../cameras/CameraView";
import { LookLive, clock } from "../cameras/Still";
import type { Cameras } from "../cameras/useCameraFrames";
import { useLiveLayers } from "../map/liveLayers";
import { useMapCanvas } from "../map/useMapCanvas";
import { useChat } from "../assistant/chatState";
import { useMode } from "../status/mode";
import { Icon } from "../../ui/Icon";
import { PAGE_ICON } from "../status/Sidebar";
import { StopButton, ToLook } from "../status/StopButton";
import type { Page } from "../status/TopBar";
import styles from "./phone.module.css";

const SWIPE_PX = 60;

interface Props {
  page: Exclude<Page, "drive" | "chat">;
  goTo: (p: Page) => void;
  cameras: Cameras;
  banners: ReactNode; // what is going on and what needs a look, above the page
  assistant: ReactNode; // the conversation, what a phone opens on; none: it opens on the overview
  openMap: () => void;
  openHealth: () => void;
  openSettings: () => void;
  signIn: () => void;
  children: ReactNode; // the tasks or the records
}

/** On a phone or in a narrow window: the conversation over the whole screen, and in a sidebar (☰, or a swipe to the
 *  right) the map, the camera and the way to the tasks, the records, driving by hand and the settings. */
export function Phone({ page, goTo, cameras, banners, assistant, openMap, openHealth, openSettings, signIn, children }: Props) {
  const { t } = useI18n();
  const { state, hello } = useRobot();
  const mode = useMode();
  const { chat } = useChat();
  const [side, setSide] = useState(false);
  const home = page === "home";
  const battery = state?.status?.battery;
  const swipe = useSwipe((right) => { if (home && assistant) setSide(right); });
  useEffect(() => {
    if (!side) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setSide(false); };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [side]);
  const leave = (then: () => void) => () => { setSide(false); then(); };
  const overview = <Overview cameras={cameras} goTo={(p) => leave(() => goTo(p))()} openMap={leave(openMap)} openSettings={leave(openSettings)} signIn={leave(signIn)} />;
  const title = home ? (assistant ? chat?.title || t("chat.new") : t("nav.home")) : t(`nav.${page}`);
  return (
    <main className={styles.phone} {...swipe}>
      <header className={styles.head}>
        {!home ? <button className={styles.icon} aria-label={t("nav.home")} onClick={() => goTo("home")}><Icon path={mdiChevronLeft} size={30} /></button>
          : assistant && <button className={styles.icon} aria-label={t("menu.label")} aria-expanded={side} onClick={() => setSide(true)}><Icon path={mdiMenu} size={26} /><ToLook /></button>}
        <button className={styles.title} title={t("status.hint")} onClick={openHealth}>
          <b>{title}</b>
          <span>{[hello?.robot.name, mode, battery != null && `${battery}%`].filter(Boolean).join(t("sep"))}</span>
        </button>
        <StopButton />
      </header>
      <div className={styles.banners}>{banners}</div>
      {home ? assistant || <div className={styles.scroll}>{overview}</div> : children}
      {side && (
        <>
          <div className={styles.shade} onClick={() => setSide(false)} />
          <aside className={styles.side} aria-label={t("menu.label")}>{overview}</aside>
        </>
      )}
    </main>
  );
}

/** The map, the front camera, who drives, and the way to the rest. */
function Overview({ cameras: { frames, still, look }, goTo, openMap, openSettings, signIn }: {
  cameras: Cameras; goTo: (p: Page) => void; openMap: () => void; openSettings: () => void; signIn: () => void;
}) {
  const { t, lang } = useI18n();
  const link = useLink();
  const caps = useCaps();
  const { state, hello, mayRun, isOwner } = useRobot();
  const hasMap = useFeature("map");
  const front = caps?.cameras.find((c) => c.role === "front");
  const owner = state?.teleop.owner;
  const row = (icon: string, name: string, go: () => void, more?: ReactNode) => (
    <button className={styles.row} onClick={go}><Icon path={icon} /><b>{name}</b>{more}<i aria-hidden>›</i></button>
  );
  return (
    <>
      {hello?.fleet && <a className={styles.row} href="../../"><b>{t("fleet.back")}</b></a>}
      {hasMap && <SmallMap open={openMap} />}
      {front && (
        <button className={styles.view} aria-label={t(front.id in still ? "cam.live" : "nav.watch")} onClick={() => (front.id in still ? look([front.id]) : goTo("drive"))}>
          <CameraView latest={() => frames.current[front.id]} /><span>{t("home.front")}{still[front.id] != null && ` ${clock(still[front.id]!, lang)}`}</span>
          {front.id in still && <LookLive />}
        </button>
      )}
      {owner && (
        <div className={styles.owner}>
          <span>{isOwner ? t("owner.youNow") : state?.teleop.owner_name ? t("owner.named", { name: state.teleop.owner_name }) : t("owner.other")}</span>
          {isOwner && <button className="btn" onClick={() => link.send({ t: "drop" })}>{t("owner.letGo")}</button>}
        </div>
      )}
      <nav>
        {row(PAGE_ICON.tasks, t("nav.tasks"), () => goTo("tasks"))}
        {row(PAGE_ICON.records, t("nav.records"), () => goTo("records"), <ToLook />)}
        {row(PAGE_ICON.drive, t(mayRun ? "nav.drive" : "nav.watch"), () => goTo("drive"))}
        {row(mdiCogOutline, t("menu.settings"), openSettings)}
        {hello && !mayRun && !hello.user.signed_in && row(mdiLogin, t("login.submit"), signIn)}
      </nav>
    </>
  );
}

/** Where the robot is; a tap opens the map itself. */
export function SmallMap({ open }: { open: () => void }) {
  const { t } = useI18n();
  const { map } = useStatic();
  const mc = useMapCanvas({ map, layers: useLiveLayers() });
  return <button className={`${styles.view} ${styles.map}`} aria-label={t("map.open")} onClick={open}><canvas ref={mc.canvas} /></button>;
}

/** A finger drawn across, more sideways than up or down. */
function useSwipe(done: (right: boolean) => void) {
  const from = useRef<{ x: number; y: number } | null>(null);
  return {
    onPointerDown: (e: PointerEvent) => { from.current = e.pointerType === "mouse" ? null : { x: e.clientX, y: e.clientY }; },
    onPointerUp: (e: PointerEvent) => {
      const a = from.current;
      from.current = null;
      if (!a) return;
      const dx = e.clientX - a.x, dy = e.clientY - a.y;
      if (Math.abs(dx) > SWIPE_PX && Math.abs(dx) > 2 * Math.abs(dy)) done(dx > 0);
    },
    onPointerCancel: () => { from.current = null; },
  };
}
