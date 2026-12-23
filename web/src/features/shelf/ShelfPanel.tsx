import { useEffect, useState } from "react";
import { useI18n } from "../../i18n";
import { useFeature, useLink, useRobot, useStatic } from "../../state/robot";
import { Hint } from "../../ui/Hint";
import { Panel } from "../../ui/Panel";
import { useToast } from "../../ui/Toast";
import { DeliveryStatus } from "./DeliveryBanner";
import styles from "./shelf.module.css";

/**
 * Move a shelf to a place, or return it home. The server drives to it and carries it around keep-out zones;
 * picking it up and setting it down are the robot's own. Or deliver: the shelf stays on board at the place until
 * someone presses Received (or the wait is over), then goes home (docs/delivery.md).
 * While a shelf is on board the server refuses manual driving: the safety box covers only the robot.
 */
export function ShelfPanel() {
  const { t, lang } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { state, canAct } = useRobot();
  const { shelves, locations, reloadShelves } = useStatic();
  const hasMapFeature = useFeature("map"), hasNav = useFeature("navigation");
  const hasMap = hasMapFeature && hasNav;
  const [shelf, setShelf] = useState("");
  const [dest, setDest] = useState("");
  const [deliver, setDeliver] = useState(false);
  const [waitMin, setWaitMin] = useState(5);
  const [remindS, setRemindS] = useState(60);
  const [shake, setShake] = useState(true);
  const [message, setMessage] = useState("");

  useEffect(reloadShelves, [reloadShelves]); // shelves move, so fetch again when the panel opens
  useEffect(() => { if (!shelf && shelves[0]) setShelf(shelves[0].id); }, [shelves, shelf]);

  const carrying = state?.status?.shelf ?? null;
  const delivery = state?.delivery ?? null;
  const name = (id: string) => shelves.find((s) => s.id === id)?.name ?? id;
  const places = locations.filter((l) => l.id !== "home" && !l.id.endsWith("_home"));
  const placeName = (id: string) => places.find((l) => l.id === id)?.name ?? id;

  if (!shelves.length) {
    return <Panel title={t("shelf.title")}><p className={styles.hint}>{t("shelf.none")}</p></Panel>;
  }
  const go = () => {
    if (deliver) {
      const request = { shelf, to: dest, message: message.trim(), wait_s: waitMin * 60, remind_s: remindS, shake, lang };
      if (link.act({ t: "delivery_start", request })) toast(t("delivery.toast", { name: name(shelf), place: placeName(dest) }));
      return;
    }
    if (!link.act({ t: "move_shelf", shelf, location: dest })) return;
    toast(t("shelf.toastMove", { name: name(shelf), place: placeName(dest) }));
  };
  return (
    <Panel title={t("shelf.title")}>
      {delivery && <DeliveryStatus />}
      {carrying && !delivery && <p className={styles.carrying}>{t("shelf.carrying", { name: name(carrying) })}</p>}
      <label className={styles.field}>
        {t("shelf.shelf")}
        <select className="field" value={shelf} onChange={(e) => setShelf(e.target.value)}>
          {shelves.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.size.map((v) => Math.round(v * 100)).join(" × ")} cm)</option>)}
        </select>
      </label>
      <label className={styles.field}>
        {t("shelf.to")}
        <select className="field" value={dest} onChange={(e) => setDest(e.target.value)}>
          <option value="">{t("shelf.choose")}</option>
          {places.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
        </select>
      </label>
      {hasMap && (
        <div className={styles.option}>
          <div className={styles.optionText}>
            <div>{t("delivery.wait")}</div>
            <div className={styles.hint}>{t("delivery.wait.hint")}</div>
          </div>
          <button className={`${styles.switch} ${deliver ? styles.on : ""}`} role="switch" aria-checked={deliver}
            aria-label={t("delivery.wait")} onClick={() => setDeliver(!deliver)} />
        </div>
      )}
      {deliver && (
        <>
          <label className={styles.inline}>
            <span>{t("delivery.waitMin")}</span>
            <input className="field" type="number" min={1} max={60} value={waitMin} style={{ width: 64 }}
              onChange={(e) => setWaitMin(Math.min(60, Math.max(1, Math.round(Number(e.target.value) || 5))))} />
            <span className={styles.unit}>{t("delivery.minutes")}</span>
          </label>
          <label className={styles.inline}>
            <span>{t("delivery.remind")}</span>
            <input className="field" type="number" min={0} max={600} step={10} value={remindS} style={{ width: 64 }}
              onChange={(e) => setRemindS(Math.min(600, Math.max(0, Math.round(Number(e.target.value) || 0))))} />
            <span className={styles.unit}>s</span>
          </label>
          <div className={styles.option}>
            <div className={styles.optionText}>{t("delivery.shake")}</div>
            <button type="button" className={`${styles.switch} ${shake ? styles.on : ""}`} role="switch" aria-checked={shake}
              aria-label={t("delivery.shake")} onClick={() => setShake(!shake)} />
          </div>
          <label className={styles.field}>
            {t("delivery.message")}
            <input className="field" value={message} maxLength={200} placeholder={t(shake ? "delivery.message.shake" : "delivery.message.default")}
              onChange={(e) => setMessage(e.target.value)} />
          </label>
        </>
      )}
      <div className="row">
        <button className="btn primary" style={{ flex: 1 }} disabled={!canAct || !shelf || !dest || !!delivery} onClick={go}>
          {t(deliver ? "delivery.start" : "shelf.move")}
        </button>
        <button className="btn" style={{ flex: 1 }} disabled={!canAct || !shelf || !!delivery}
          onClick={() => { if (link.act({ t: "return_shelf", shelf })) toast(t("shelf.toastReturn", { name: name(shelf) })); }}>
          {t("shelf.return")}
        </button>
      </div>
      <Hint className={styles.hint} more={t(deliver ? "delivery.hint.more" : "shelf.hint.more")}>{t(deliver ? "delivery.hint" : "shelf.hint")}</Hint>
    </Panel>
  );
}
