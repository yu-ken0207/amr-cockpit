import { useEffect, useState } from "react";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { useMapState, useRouteSummary } from "./mapState";
import styles from "./map.module.css";
import { arrivalYaw, SIDES } from "./pin";

/** What can be done with the spot picked on the map: go there, or keep it as a place (admins). */
export function PinRow({ onGo }: { onGo?: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const { canAct, hello } = useRobot();
  const ms = useMapState();
  const summary = useRouteSummary();
  const [naming, setNaming] = useState(false);
  const [name, setName] = useState("");
  const [side, setSide] = useState("");
  const [busy, setBusy] = useState(false);
  const pin = ms.pin;
  useEffect(() => { if (!pin) setNaming(false); }, [pin]);
  if (!pin) return null;

  const save = async () => {
    const yaw = side ? Number(side) : arrivalYaw(ms.route?.points ?? []);
    setBusy(true);
    const { saved, detail } = await api.addPlace(name.trim(), { x: pin[0], y: pin[1], theta: yaw });
    setBusy(false);
    if (!saved) {
      toast(detail === "name_taken" ? t("places.nameTaken") : detail === "in_wall" ? t("places.inWall") : t("patrol.set.saveFail", { detail }), true);
      return;
    }
    toast(t("places.saved", { name: name.trim() }));
    setName(""); setSide(""); ms.setPin(null);
  };

  if (naming) {
    return (
      <form className={styles.pinRow} onSubmit={(e) => { e.preventDefault(); void save(); }}
        onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); setNaming(false); } }}>
        <input className="field" autoFocus value={name} maxLength={40} placeholder={t("places.name")} aria-label={t("places.name")}
          onChange={(e) => setName(e.target.value)} />
        <select className="field" value={side} aria-label={t("places.facing")} onChange={(e) => setSide(e.target.value)}>
          <option value="">{t("places.facing.auto")}</option>
          {SIDES.map((s) => <option key={s.key} value={s.yaw}>{t("places.facing.to", { side: t(`places.side.${s.key}`) })}</option>)}
        </select>
        <button className="btn primary" type="submit" disabled={busy || !name.trim()}>{t("places.add")}</button>
        <button className="btn" type="button" onClick={() => setNaming(false)}>{t("map.pin.back")}</button>
      </form>
    );
  }
  return (
    <div className={styles.pinRow}>
      <span className={styles.summary}>{ms.route ? summary(ms.route) : ms.routeMissing ? t("route.none") : "…"}</span>
      <button className="btn primary" disabled={(!canAct && !ms.dry) || !ms.route} onClick={() => { ms.goPin(); onGo?.(); }}>
        {t(ms.dry ? "dry.map.goPin" : "map.goPin")}
      </button>
      {hello?.user.role === "admin" && <button className="btn" disabled={!ms.route} onClick={() => setNaming(true)}>{t("map.pin.save")}</button>}
      <button className="btn" onClick={() => ms.setPin(null)}>{t("map.pin.clear")}</button>
    </div>
  );
}
