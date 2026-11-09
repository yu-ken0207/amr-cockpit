import { useEffect, useState } from "react";
import { useI18n } from "../../i18n";
import { useLink, useRobot, useStatic } from "../../state/robot";
import { Panel } from "../../ui/Panel";
import { useToast } from "../../ui/Toast";
import styles from "./shelf.module.css";

/**
 * Move a shelf to a place, or return it home. The server drives to it and carries it around keep-out zones;
 * picking it up and setting it down are the robot's own.
 * While a shelf is on board the server refuses manual driving: the safety box covers only the robot.
 */
export function ShelfPanel() {
  const { t } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { state, canAct } = useRobot();
  const { shelves, locations, reloadShelves } = useStatic();
  const [shelf, setShelf] = useState("");
  const [dest, setDest] = useState("");

  useEffect(reloadShelves, [reloadShelves]); // shelves move, so fetch again when the panel opens
  useEffect(() => { if (!shelf && shelves[0]) setShelf(shelves[0].id); }, [shelves, shelf]);

  const carrying = state?.status?.shelf ?? null;
  const name = (id: string) => shelves.find((s) => s.id === id)?.name ?? id;
  const places = locations.filter((l) => l.id !== "home" && !l.id.endsWith("_home"));

  if (!shelves.length) {
    return <Panel title={t("shelf.title")}><p className={styles.hint}>{t("shelf.none")}</p></Panel>;
  }
  return (
    <Panel title={t("shelf.title")}>
      {carrying && <p className={styles.carrying}>{t("shelf.carrying", { name: name(carrying) })}</p>}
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
      <div className="row">
        <button className="btn primary" style={{ flex: 1 }} disabled={!canAct || !shelf || !dest}
          onClick={() => {
            if (!link.act({ t: "move_shelf", shelf, location: dest })) return;
            toast(t("shelf.toastMove", { name: name(shelf), place: places.find((l) => l.id === dest)?.name ?? dest }));
          }}>{t("shelf.move")}</button>
        <button className="btn" style={{ flex: 1 }} disabled={!canAct || !shelf}
          onClick={() => { if (link.act({ t: "return_shelf", shelf })) toast(t("shelf.toastReturn", { name: name(shelf) })); }}>
          {t("shelf.return")}
        </button>
      </div>
      <p className={styles.hint}>{t("shelf.hint")}</p>
    </Panel>
  );
}
