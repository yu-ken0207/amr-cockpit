import { useState } from "react";
import type { PlaceNotes } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useRobot, useStatic } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { TextField } from "../settings/parts";
import { Facing } from "./Facing";
import { useMapState } from "./mapState";
import styles from "./map.module.css";

/** The saved place tapped on the map: go there, or (admins) rename, move and remove it. */
export function PlaceRow({ onGo }: { onGo?: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const { canAct, hello } = useRobot();
  const { locations, shelves } = useStatic();
  const ms = useMapState();
  const [tries, setTries] = useState(0); // a name refused: the field shows the kept one again
  const [sure, setSure] = useState(false);
  const place = locations.find((l) => l.id === ms.place);
  if (!place) return null;
  const fixed = shelves.some((s) => s.home === place.id);

  const told = ({ saved, detail }: { saved: PlaceNotes | null; detail: string }, said: string) => {
    toast(saved ? said : detail === "name_taken" ? t("places.nameTaken") : t("patrol.set.saveFail", { detail }), !saved);
    return !!saved;
  };

  if (!ms.editing) {
    return (
      <div className={styles.pinRow}>
        <b>{place.name}</b>
        <button className="btn primary" disabled={!canAct && !ms.dry} onClick={() => { ms.goDest(); onGo?.(); }}>{t(ms.dry ? "dry.map.go" : "map.go")}</button>
        {hello?.user.role === "admin" && <button className="btn" onClick={() => ms.setEditing(true)}>{t("account.edit")}</button>}
        <button className="btn" onClick={() => ms.setPlace(null)}>{t("map.pin.clear")}</button>
      </div>
    );
  }
  return (
    <div className={styles.placeEdit}>
      <div className={styles.pinRow}>
        <TextField key={`${place.id}${place.name}${tries}`} label={t("places.name")} value={place.name} maxLength={40}
          onSave={async (v) => { if (!v.trim() || !told(await api.editPlace(place.id, { name: v.trim() }), t("patrol.set.saved"))) setTries((n) => n + 1); }} />
        {!fixed && (
          <button className={`btn ${sure ? "danger" : ""}`} onBlur={() => setSure(false)}
            onClick={async () => {
              if (!sure) { setSure(true); return; }
              if (told(await api.removePlace(place.id), t("orders.gone"))) ms.setPlace(null);
            }}>{t(sure ? "patrol.set.removeSure" : "patrol.set.remove")}</button>
        )}
        <button className="btn primary" onClick={() => ms.setEditing(false)}>{t("places.done")}</button>
      </div>
      {fixed ? <span className={styles.summary}>{t("places.fixed")}</span> : (
        <div className={styles.pinRow}>
          <Facing value={(ms.draft ?? place).theta} onPick={(yaw) => { if (yaw != null) ms.facePlace(yaw); }} />
          <span className={styles.summary}>{t("places.drag")}</span>
        </div>
      )}
    </div>
  );
}
