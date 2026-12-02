import { useEffect, useMemo, useState } from "react";
import type { EvidencePhoto, MapInfo } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { useStatic } from "../../state/robot";
import styles from "./photos.module.css";

const CAMERA: Record<string, UiKey> = { front: "photos.front", back: "photos.back" };

/** When a photo was taken, from its "YYYY-MM-DD HH:MM:SS" (the robot's local time). */
const when = (p: EvidencePhoto) => new Date(p.time.replace(" ", "T"));

/** The evidence photos (the top bar's photo button), newest first by day; one opens big with where it was taken.
 *  Evidence is only looked at here, never deleted. */
export function PhotosModal({ focus, onClose }: { focus: string | null; onClose: () => void }) {
  const { t, lang } = useI18n();
  const [photos, setPhotos] = useState<EvidencePhoto[] | null>(null);
  const [open, setOpen] = useState<string | null>(focus);
  useEffect(() => { void api.photos().then((d) => setPhotos(d?.photos ?? [])); }, []);
  const at = photos?.findIndex((p) => p.id === open) ?? -1;
  const shown = at >= 0 ? photos![at]! : null;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { if (open) setOpen(null); else onClose(); }
      else if (shown && photos && e.key === "ArrowLeft" && at > 0) setOpen(photos[at - 1]!.id);
      else if (shown && photos && e.key === "ArrowRight" && at < photos.length - 1) setOpen(photos[at + 1]!.id);
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [open, shown, at, photos, onClose]);

  const days = useMemo(() => {
    const out: { day: string; photos: EvidencePhoto[] }[] = [];
    for (const p of photos ?? []) {
      const day = when(p).toLocaleDateString(lang, { year: "numeric", month: "long", day: "numeric", weekday: "short" });
      if (out.at(-1)?.day === day) out.at(-1)!.photos.push(p); else out.push({ day, photos: [p] });
    }
    return out;
  }, [photos, lang]);
  const hhmm = (p: EvidencePhoto) => when(p).toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit" });

  return (
    <div className={styles.modal} onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`glass ${styles.panel}`} role="dialog" aria-label={t("photos.title")}>
        <header className={styles.head}>
          {shown ? <button className={styles.back} onClick={() => setOpen(null)}>‹ {t("photos.all")}</button>
            : <h2>{t("photos.title")}</h2>}
          <div className={styles.spacer} />
          {shown && photos && (
            <>
              <button className="btn" disabled={at <= 0} aria-label={t("photos.newer")} onClick={() => setOpen(photos[at - 1]!.id)}>‹</button>
              <button className="btn" disabled={at >= photos.length - 1} aria-label={t("photos.older")}
                onClick={() => setOpen(photos[at + 1]!.id)}>›</button>
            </>
          )}
          <button className="btn" onClick={onClose}>{t("map.close")}</button>
        </header>
        <div className={styles.body}>
          {shown ? <Detail photo={shown} /> : photos && !photos.length ? <p className={styles.empty}>{t("photos.empty")}</p> : (
            days.map((d) => (
              <section key={d.day}>
                <h3 className={styles.day}>{d.day}</h3>
                <div className={styles.grid}>
                  {d.photos.map((p) => (
                    <button key={p.id} className={styles.thumb} onClick={() => setOpen(p.id)}>
                      {p.cameras[0] && <img src={api.photo(p.id, p.cameras[0])} alt="" loading="lazy" />}
                      <span>{hhmm(p)}</span>
                    </button>
                  ))}
                </div>
              </section>
            ))
          )}
        </div>
      </div>
    </div>
  );
}

function Detail({ photo }: { photo: EvidencePhoto }) {
  const { t, lang } = useI18n();
  const { map } = useStatic();
  const here = map && photo.map_id === map.map_id && photo.x != null && photo.y != null ? spot(map, photo.x, photo.y) : null;
  return (
    <div className={styles.detail}>
      <div className={styles.shots}>
        {photo.cameras.map((c) => (
          <figure key={c}>
            <a href={api.photo(photo.id, c)} target="_blank" rel="noreferrer"><img src={api.photo(photo.id, c)} alt={t(CAMERA[c] ?? "photos.camera")} /></a>
            <figcaption>{CAMERA[c] ? t(CAMERA[c]) : c}</figcaption>
          </figure>
        ))}
      </div>
      <div className={styles.facts}>
        <div><span>{t("photos.taken")}</span><b>{when(photo).toLocaleString(lang)}</b></div>
        {photo.battery != null && <div><span>{t("photos.battery")}</span><b>{photo.battery}%</b></div>}
        {here && map && (
          <div className={styles.where}>
            <span>{t("photos.where")}</span>
            <div className={styles.mapBox}>
              <img src={`data:image/png;base64,${map.image}`} alt="" />
              <i style={{ left: `${here[0]}%`, top: `${here[1]}%` }} />
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

/** Where (x, y) in metres is on the map image, in percent of its width and height (the image's top row is north). */
export function spot(m: MapInfo, x: number, y: number): [number, number] | null {
  const col = (x - m.origin_x) / m.resolution, row = (m.origin_y + m.height * m.resolution - y) / m.resolution;
  if (col < 0 || row < 0 || col > m.width || row > m.height) return null;
  return [(col / m.width) * 100, (row / m.height) * 100];
}
