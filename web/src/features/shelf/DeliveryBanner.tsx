import { useEffect, useState } from "react";
import { useI18n } from "../../i18n";
import { ThisTime } from "../status/ThisTime";
import { useLink, useRobot } from "../../state/robot";
import banner from "../patrol/patrol.module.css";
import follow from "../follow/follow.module.css";
import styles from "./shelf.module.css";

function useNow(on: boolean): number {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!on) return;
    setNow(Date.now() / 1000); // the first second too: it was last set before the wait began
    const id = window.setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => window.clearInterval(id);
  }, [on]);
  return now;
}

function left(s: number): string {
  const m = Math.floor(s / 60), r = Math.floor(s % 60);
  return `${m}:${String(r).padStart(2, "0")}`;
}

/** Where a delivery is, and, while it waits, Received: for anyone looking, not only whoever drives. */
export function DeliveryStatus({ compact = false }: { compact?: boolean }) {
  const { t } = useI18n();
  const link = useLink();
  const { state } = useRobot();
  const d = state?.delivery;
  const now = useNow(d?.phase === "waiting");
  if (!d) return null;
  const waiting = d.phase === "waiting";
  return (
    <div className={compact ? "" : styles.delivery} role="status">
      <div className={compact ? banner.nowLine : styles.deliveryLine}>
        {t(waiting && d.shake ? "delivery.phase.waitingShake" : `delivery.phase.${d.phase}`, { name: d.shelf_name, place: d.to_name })}
        {waiting && d.until != null && <em>{t("sep")}{t("delivery.left", { t: left(Math.max(0, d.until - now)) })}</em>}
      </div>
      <ThisTime changed={d.changed} className={compact ? banner.nowLine : styles.hint} />
      <div className={banner.acts}>
        {waiting && (
          <button className="btn primary" onClick={() => link.send({ t: "delivery_received", run: d.run })}>
            {t("delivery.received")}
          </button>
        )}
        <button className={`btn ${follow.danger}`} onClick={() => link.send({ t: "delivery_stop" })}>{t("delivery.stop")}</button>
      </div>
    </div>
  );
}

/** While a delivery runs. Replaces the navigation banner. */
export function DeliveryBanner() {
  const { t } = useI18n();
  const { state } = useRobot();
  const d = state?.delivery;
  if (!d) return null;
  return (
    <div className={`glass ${banner.banner}`} role="status">
      <div className={banner.bannerHead}>
        {t("delivery.banner", { place: d.to_name })}
      </div>
      <DeliveryStatus compact />
    </div>
  );
}
