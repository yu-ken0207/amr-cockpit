import type { AssistantHold } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { useLink, useRobot } from "../../state/robot";
import banner from "../patrol/patrol.module.css";
import styles from "./chat.module.css";
import { left, useNow } from "./clock";

const kind = (hold: AssistantHold) => (hold.kind === "person_down" && !hold.sure ? "sentry.kind.person_down_unsure" as const : `sentry.kind.${hold.kind}` as const);

/** The task waits for somebody lying on the floor, or smoke: what was seen, how long it still waits, and the two choices. */
export function HoldBanner({ hold }: { hold: AssistantHold }) {
  const { t } = useI18n();
  const { mayRun } = useRobot();
  const now = useNow();
  return (
    <div className={`glass ${banner.banner}`} role="alert">
      <div className={banner.bannerHead}>{t("hold.title", { what: t(kind(hold)) })}</div>
      <div className={banner.nowLine}>{[hold.where, t(hold.sure ? "hold.until" : "hold.untilMaybe", { left: left(hold.until, now) })].filter(Boolean).join(t("sep"))}</div>
      {mayRun && <div className={banner.acts}><Choices /></div>}
    </div>
  );
}

/** The same in the conversation. */
export function HoldNeeds({ hold, mayRun }: { hold: AssistantHold; mayRun: boolean }) {
  const { t } = useI18n();
  const now = useNow();
  return (
    <div className={styles.needs}>
      <p><b>{t("hold.title", { what: t(kind(hold)) })}</b></p>
      <p className={styles.hint}>{t(hold.sure ? "hold.until" : "hold.untilMaybe", { left: left(hold.until, now) })}</p>
      {mayRun && <div className={styles.pair}><Choices /></div>}
    </div>
  );
}

function Choices() {
  const { t } = useI18n();
  const link = useLink();
  return (
    <>
      <button className="btn" onClick={() => link.send({ t: "assistant_hold", then: "home" })}>{t("sentry.home")}</button>
      <button className="btn primary" onClick={() => link.send({ t: "assistant_hold", then: "continue" })}>{t("hold.continue")}</button>
    </>
  );
}
