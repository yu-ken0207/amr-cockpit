import { useEffect, useState, type ReactNode } from "react";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { placed, runTime, type Mark, type Pair } from "./compare";
import styles from "./compare.module.css";
import wipe from "./patrol.module.css";

function Photo({ run, photo, label, marks }: { run: string; photo: string; label: string; marks: Mark[] }) {
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  return (
    <>
      <figcaption><b>{label}</b><span>{runTime(run)}</span></figcaption>
      <div className={styles.ph}>
        <img src={api.patrolPhoto(run, photo)} alt={label} loading="lazy"
          onLoad={(e) => setSize({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight })} />
        {marks.map((m, i) => {
          const at = placed(m, size);
          return at && (
            <div key={i} className={styles.box} style={at}>
              <span className={`${styles.tag} ${parseFloat(at.top) < 14 ? styles.under : ""} ${parseFloat(at.left) > 60 ? styles.right : styles.left}`}>{m.name}</span>
            </div>
          );
        })}
      </div>
    </>
  );
}

/** An earlier round's photo beside this round's, what changed in a box with its name; `small`: a thumbnail of the two. */
export function BeforeAfter({ pair, marked = true, small = false }: { pair: Pair; marked?: boolean; small?: boolean }) {
  const { t } = useI18n();
  const on = (side: Mark["on"]) => (marked ? pair.marks.filter((m) => m.on === side) : []);
  return (
    <div className={`${styles.wrap} ${small ? styles.small : styles.big}`}>
      <div className={styles.two}>
        <figure><Photo {...pair.before} label={t("patrol.change.before")} marks={on("before")} /></figure>
        <figure className={styles.now}><Photo {...pair.now} label={t("patrol.change.after")} marks={on("now")} /></figure>
      </div>
    </div>
  );
}

/** The two large: where, what is to be done, one sentence, the photos, and `actions`. */
export function CompareView({ pair, place, state, said, marked, actions, onClose }: {
  pair: Pair; place: string; state: string; said: string; marked: boolean; actions?: ReactNode; onClose: () => void;
}) {
  const { t } = useI18n();
  const [boxes, setBoxes] = useState(marked);
  const [wiping, setWiping] = useState(false);
  const [at, setAt] = useState(50);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopImmediatePropagation(); onClose(); } };
    addEventListener("keydown", onKey, true);
    return () => removeEventListener("keydown", onKey, true);
  }, [onClose]);
  return (
    <div className={styles.shade} onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={styles.card} role="dialog" aria-label={said}>
        <div className={styles.top}><span className={styles.place}>{place}</span><span className={styles.state}>{state}</span></div>
        <div className={styles.said}>{said}</div>
        {wiping ? (
          <>
            <div className={wipe.wipe}>
              <img src={api.patrolPhoto(pair.before.run, pair.before.photo)} alt={t("patrol.change.before")} />
              <img src={api.patrolPhoto(pair.now.run, pair.now.photo)} alt={t("patrol.change.after")} style={{ clipPath: `inset(0 0 0 ${at}%)` }} />
              <span className={wipe.wipeLine} style={{ left: `${at}%` }} />
              <span className={wipe.wipeTag} style={{ left: 10 }}>{t("patrol.change.before")}</span>
              <span className={wipe.wipeTag} style={{ right: 10 }}>{t("patrol.change.after")}</span>
            </div>
            <input type="range" min={0} max={100} value={at} aria-label={t("patrol.change.slider")}
              onChange={(e) => setAt(Number(e.target.value))} style={{ width: "100%", marginTop: 10 }} />
          </>
        ) : <BeforeAfter pair={pair} marked={boxes} />}
        <div className={styles.actions}>
          {actions}
          <span className={styles.spacer} />
          {!boxes && pair.marks.length > 0 && !wiping && <button className="btn" onClick={() => setBoxes(true)}>{t("patrol.compare.mark")}</button>}
          <button className="btn" onClick={() => setWiping(!wiping)}>{t(wiping ? "patrol.compare.beside" : "patrol.compare.wipe")}</button>
          <button className="btn" onClick={onClose}>{t("map.close")}</button>
        </div>
      </div>
    </div>
  );
}
