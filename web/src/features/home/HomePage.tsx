import type { ReactNode } from "react";
import type { UpcomingItem } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { useCaps, useFeature, useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { CameraView } from "../cameras/CameraView";
import type { Cameras } from "../cameras/useCameraFrames";
import { LookLive, clock } from "../cameras/Still";
import { DockButtons, GoRow } from "../map/GoRow";
import { PinRow } from "../map/PinRow";
import { PlaceRow } from "../map/PlaceRow";
import { useLiveLayers } from "../map/liveLayers";
import { useMapState } from "../map/mapState";
import { useMapCanvas } from "../map/useMapCanvas";
import { IconBox } from "../../ui/Icon";
import { ICONS, NAME_OF } from "../tasks/icons";
import { useUpcoming } from "../tasks/TasksPage";
import map from "../map/map.module.css";
import styles from "./home.module.css";
import { whenShort } from "./when";

interface Props {
  cameras: Cameras;
  banners: ReactNode; // what is going on and what needs a look, over the map
  drive: () => void;
  openMap: () => void;
  openNext: (kind: UpcomingItem["kind"]) => void;
}

/** What the home, tasks and records pages are in on a computer: the left side, the page under its head, and the
 *  assistant's column when there is one. */
export function Shell({ side, head, assistant, children }: { side: ReactNode; head: ReactNode; assistant: ReactNode; children: ReactNode }) {
  return <main className={styles.page}>{side}<div className={styles.main}>{head}{children}</div>{assistant}</main>;
}

/** The home screen: the map the largest, under it the cameras and what comes next. Nothing here drives by hand: a
 *  camera opens the driving view. */
export function HomePage({ cameras: { frames, still, look }, banners, drive, openMap, openNext }: Props) {
  const { t, lang } = useI18n();
  const caps = useCaps();
  const { mayRun } = useRobot();
  const hasMap = useFeature("map");
  const front = caps?.cameras.find((c) => c.role === "front");
  const back = caps?.cameras.find((c) => c.role === "back");
  const camera = (id: string, name: string) => (
    <button className={styles.view} aria-label={`${name}, ${t(id in still ? "cam.live" : mayRun ? "nav.drive" : "nav.watch")}`} onClick={id in still ? () => look([id]) : drive}>
      <CameraView latest={() => frames.current[id]} /><span>{name}{still[id] != null && ` ${clock(still[id]!, lang)}`}</span>
      {id in still && <LookLive />}
    </button>
  );
  return (
    <>
      <div className={styles.top}>
        {hasMap ? <HomeMap openMap={openMap} /> : front && camera(front.id, t("home.front"))}
        <div className={styles.banners}>{banners}</div>
      </div>
      <div className={styles.cards}>
        {hasMap && front && camera(front.id, t("home.front"))}
        {back && camera(back.id, t("home.rear"))}
        <Next open={openNext} />
      </div>
    </>
  );
}

function HomeMap({ openMap }: { openMap: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const { map: info } = useStatic();
  const ms = useMapState();
  const canNavigate = useFeature("navigation");
  const live = useLiveLayers();
  const mc = useMapCanvas({
    map: info, layers: live,
    onGrab: (p, view) => ms.grabPlace(view, p),
    onGrabMove: (p) => { ms.dragPlace(p); },
    onGrabEnd: (_, moved) => { ms.dropPlace(moved); },
    onClick: (p) => {
      if (!canNavigate || ms.tapPlace(mc.view.current, p)) return;
      ms.setPin(p);
      toast(t("toast.pinDropped"));
    },
  });
  return (
    <section className={`glass ${styles.card}`} aria-label={t("map.title")}>
      <div className={styles.map}>
        <canvas ref={mc.canvas} style={{ cursor: mc.panning ? "grabbing" : canNavigate ? "pointer" : "grab" }} {...mc.handlers} />
        <div className={map.zoomBar}>
          <button className={map.tool} title={t("map.zoomIn")} aria-label={t("map.zoomIn")} onClick={() => mc.zoomBy(1.5)}>+</button>
          <button className={map.tool} title={t("map.zoomOut")} aria-label={t("map.zoomOut")} onClick={() => mc.zoomBy(1 / 1.5)}>−</button>
          <button className={map.tool} title={t("map.fit")} aria-label={t("map.fit")} onClick={mc.fit}>⤢</button>
        </div>
      </div>
      <div className={styles.foot}>
        {ms.place ? <PlaceRow key={ms.place} /> : ms.pin && !ms.nav ? <PinRow /> : <GoRow />}
        <span className={styles.space} />
        <DockButtons />
        <button className="btn" title={t("map.open")} onClick={openMap}>{t("home.editMap")}</button>
      </div>
    </section>
  );
}

/** What the robot does next by itself (upcoming.py on the server). */
function Next({ open }: { open: (kind: UpcomingItem["kind"]) => void }) {
  const { t, lang } = useI18n();
  const items = useUpcoming();
  const until = (i: UpcomingItem) => (i.until ? t("sentry.until", { at: whenShort(i.until, t("home.tomorrow"), lang) }) : "");
  return (
    <section className={`glass ${styles.card}`} aria-label={t("home.next")}>
      <h2>{t("home.next")}</h2>
      <div className={styles.next}>
        {items?.length === 0 && <p>{t("home.next.none")}</p>}
        {items?.map((i, n) => (
          <button key={`${i.kind}${i.id}${n}`} onClick={() => open(i.kind)}>
            <IconBox path={ICONS[NAME_OF[i.kind]]!} />
            <span><b>{i.kind === "sentry" ? t("chip.sentry") : i.name}</b>
              <span>{[whenShort(i.at, t("home.tomorrow"), lang), until(i)].filter(Boolean).join(" ")}</span></span>
          </button>
        ))}
      </div>
    </section>
  );
}
