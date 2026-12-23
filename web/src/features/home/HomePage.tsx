import { useEffect, useState, type ReactNode } from "react";
import type { UpcomingItem } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useCaps, useFeature, useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { CameraView } from "../cameras/CameraView";
import type { CameraFrames } from "../cameras/useCameraFrames";
import { DockButtons, GoRow } from "../map/GoRow";
import { useLiveLayers } from "../map/liveLayers";
import { useMapState } from "../map/mapState";
import { useMapCanvas } from "../map/useMapCanvas";
import map from "../map/map.module.css";
import styles from "./home.module.css";
import { whenShort } from "./when";

const NEXT_EVERY_MS = 60_000;

interface Props {
  frames: CameraFrames;
  assistant: ReactNode; // its column, when there is one
  banners: ReactNode; // what is going on and what needs a look, over the map
  drive: () => void;
  openMap: () => void;
  openNext: (kind: UpcomingItem["kind"]) => void;
}

/** The home screen: the map the largest, under it the cameras and what comes next, the assistant on the right. Nothing
 *  here drives by hand: that is the driving view, one button away. */
export function HomePage({ frames, assistant, banners, drive, openMap, openNext }: Props) {
  const { t } = useI18n();
  const caps = useCaps();
  const { mayRun } = useRobot();
  const hasMap = useFeature("map");
  const front = caps?.cameras.find((c) => c.role === "front");
  const back = caps?.cameras.find((c) => c.role === "back");
  const go = <button className="btn primary" onClick={drive}>{t(mayRun ? "nav.drive" : "nav.watch")}</button>;
  const camera = (id: string, name: string, foot?: ReactNode) => (
    <section className={`glass ${styles.card}`} aria-label={name}>
      <div className={styles.view}><CameraView latest={() => frames.current[id]} /><span>{name}</span></div>
      {foot && <div className={styles.foot}>{foot}</div>}
    </section>
  );
  return (
    <main className={styles.page}>
      <div className={styles.main}>
        <div className={styles.top}>
          {hasMap ? <HomeMap openMap={openMap} /> : front && camera(front.id, t("home.front"), go)}
          <div className={styles.banners}>{banners}</div>
        </div>
        <div className={styles.cards}>
          {hasMap && front && camera(front.id, t("home.front"), go)}
          {back && camera(back.id, t("home.rear"))}
          <Next open={openNext} more={!front && go} />
        </div>
      </div>
      {assistant}
    </main>
  );
}

function HomeMap({ openMap }: { openMap: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const { canAct } = useRobot();
  const { map: info } = useStatic();
  const ms = useMapState();
  const canNavigate = useFeature("navigation");
  const live = useLiveLayers();
  const mc = useMapCanvas({
    map: info, layers: live,
    onClick: (p) => {
      if (!canNavigate) return;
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
        <GoRow />
        {ms.pin && !ms.nav && (
          <button className="btn primary" disabled={(!canAct && !ms.dry) || !ms.route} onClick={ms.goPin}>{t(ms.dry ? "dry.map.goPin" : "map.goPin")}</button>
        )}
        <span className={styles.space} />
        <DockButtons />
        <button className="btn" title={t("map.open")} onClick={openMap}>{t("home.editMap")}</button>
      </div>
    </section>
  );
}

/** What the robot does next by itself (upcoming.py on the server). */
function Next({ open, more }: { open: (kind: UpcomingItem["kind"]) => void; more: ReactNode }) {
  const { t, lang } = useI18n();
  const { state } = useRobot();
  const [items, setItems] = useState<UpcomingItem[] | null>(null);
  // again when something started or ended, a route or an order changed, and as time goes by
  const key = [state?.patrol?.run, state?.sentry?.session, state?.sentry_once?.at, state?.records_rev, state?.assistant?.state].join("|");
  useEffect(() => {
    const load = () => void api.upcoming().then((got) => { if (got) setItems(got.items); });
    load();
    const id = setInterval(load, NEXT_EVERY_MS);
    return () => clearInterval(id);
  }, [key]);
  const until = (i: UpcomingItem) => (i.until ? t("sentry.until", { at: whenShort(i.until, t("home.tomorrow"), lang) }) : "");
  return (
    <section className={`glass ${styles.card}`} aria-label={t("home.next")}>
      <h2>{t("home.next")}</h2>
      <div className={styles.next}>
        {items?.length === 0 && <p>{t("home.next.none")}</p>}
        {items?.map((i, n) => (
          <button key={`${i.kind}${i.id}${n}`} onClick={() => open(i.kind)}>
            <b className="num">{whenShort(i.at, t("home.tomorrow"), lang)}</b>
            <span>{i.kind === "sentry" ? `${t("sentry.title")} · ${until(i)}` : i.name}</span>
          </button>
        ))}
      </div>
      {more && <div className={styles.foot}>{more}</div>}
    </section>
  );
}
