import { useEffect, useState } from "react";
import { useI18n } from "../../i18n";
import { useLink, useRobot } from "../../state/robot";
import styles from "./assistant.module.css";
import { stepText } from "./steps";

/** While the assistant has a plan, proposed or running: what it is doing, a tap opens the drawer, and Stop. Without
 *  `onToggle` the conversation is beside it already. */
export function AssistantBar({ open, onToggle }: { open: boolean; onToggle?: () => void }) {
  const { t, lang } = useI18n();
  const link = useLink();
  const { state } = useRobot();
  const live = state?.assistant;
  const [now, setNow] = useState(Date.now() / 1000);
  const asking = live?.state === "running" && live.phase === "asking";
  useEffect(() => {
    if (!asking) return;
    const id = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(id);
  }, [asking]);
  if (!live || !["planning", "proposed", "running"].includes(live.state)) return null;
  const step = live.steps[live.at];
  const s = live.question ? Math.max(0, Math.round(live.question.until - now)) : 0;
  const doing = live.state === "planning" ? t("assistant.planning")
    : live.state === "proposed" ? t(live.offer ? "assistant.bar.offer" : "assistant.bar.proposed")
      : live.hold ? t("hold.bar")
      : live.phase === "thinking" ? t("assistant.thinking")
        : live.phase === "waiting_start" ? t("assistant.bar.waiting")
          : live.phase === "held" ? t("chat.held") : asking ? t("assistant.bar.asking", { left: `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` })
            : step ? t("assistant.bar.step", { n: live.at + 1, of: live.steps.length, what: stepText(step, t, lang) }) : "";
  const attention = live.state === "proposed" || live.phase === "waiting_start" || live.phase === "held" || asking || !!live.hold;

  return (
    <div className={`glass ${styles.bar}`} role="status">
      <button className={styles.barText} onClick={onToggle} aria-expanded={open}>
        <span className={styles.barGoal}>{t("assistant.bar.title", { goal: live.goal })}</span>
        <span className={`${styles.barNow} ${attention ? styles.ask : ""}`}>{doing}</span>
      </button>
      {onToggle && <button className="btn" onClick={onToggle}>{t(open ? "assistant.hide" : "assistant.open")}</button>}
      {live.state !== "planning" && <button className={`btn ${live.offer ? "" : "danger"}`} onClick={() => link.send({ t: "assistant_stop" })}>{t(live.offer ? "assistant.offer.no" : live.state === "proposed" ? "assistant.cancel" : "assistant.stop")}</button>}
    </div>
  );
}
