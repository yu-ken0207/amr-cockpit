import { mdiHandBackRightOutline } from "@mdi/js";
import { useI18n } from "../../i18n";
import { useLink, useRobot } from "../../state/robot";
import { Icon } from "../../ui/Icon";
import { useToast } from "../../ui/Toast";
import { usePatrol } from "../patrol/patrolState";
import styles from "./status.module.css";

/** The emergency stop, for anyone; gone while it is latched (EStopBanner releases it). */
export function StopButton({ large = false }: { large?: boolean }) {
  const { t } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { state, connected } = useRobot();
  if (!connected || state?.estop) return null;
  return (
    <button className={`chip ${styles.estopButton} ${styles.keep} ${large ? styles.large : ""}`} title={t("estop.buttonHint")} data-tip="estop"
      onClick={() => { if (!link.send({ t: "estop" })) toast(t("estop.notSent"), true); }}>
      {large && <Icon path={mdiHandBackRightOutline} />}{t("estop.button")}
    </button>
  );
}

/** By the records: how many incidents are open, or that something there is new. */
export function ToLook() {
  const { t } = useI18n();
  const { state } = useRobot();
  const { unseen } = usePatrol();
  const open = state?.incidents?.open ?? 0;
  return open || unseen ? <span className={styles.toLook}>{open || t("nav.new")}</span> : null;
}
