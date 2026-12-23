import { useEffect, useState } from "react";
import { useI18n } from "../../i18n";
import { useLink, useRobot } from "../../state/robot";
import styles from "./status.module.css";

const CONFIRM_MS = 4000;

/** While the emergency stop is latched: who pressed it, and a release that needs a second press. */
export function EStopBanner() {
  const { t } = useI18n();
  const link = useLink();
  const { state, hello, mayRun } = useRobot();
  const [confirming, setConfirming] = useState(false);
  const estop = state?.estop ?? null;

  useEffect(() => {
    if (!confirming) return;
    const id = setTimeout(() => setConfirming(false), CONFIRM_MS);
    return () => clearTimeout(id);
  }, [confirming]);
  useEffect(() => { if (!estop) setConfirming(false); }, [estop]);

  if (!estop) return null;
  const mine = estop.by === hello?.you;
  return (
    <div className={styles.estopBanner} role="alert">
      <div className={styles.estopText}>
        <b>{t("estop.active")}</b>
        <span>{t(mine ? "estop.byYou" : "estop.byOther")}{t("sep")}{t("estop.hint")}</span>
      </div>
      {mayRun && <button className={`btn ${confirming ? "primary" : ""}`}
        onClick={() => { if (confirming) link.send({ t: "estop_release" }); else setConfirming(true); }}>
        {t(confirming ? "estop.confirm" : "estop.release")}
      </button>}
    </div>
  );
}
