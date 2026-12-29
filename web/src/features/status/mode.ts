import { useI18n } from "../../i18n";
import { isCharging, useRobot } from "../../state/robot";

/** What the robot is doing now, in a word or two. */
export function useMode(): string {
  const { t } = useI18n();
  const { state, connected } = useRobot();
  if (!connected && state) return t("link.lost");
  if (!state) return t("link.connecting");
  const tp = state.teleop, st = state.status;
  if (state.assistant?.state === "running") return t("mode.assistant");
  if (state.guard) return t(state.guard.phase === "going_home" ? "mode.guard.home" : "mode.guard");
  if (tp.retrace.active) return t("mode.retracing");
  if (state.follow) return t("mode.following");
  if (state.guide) return t("mode.guiding");
  if (state.delivery) return t(state.delivery.phase === "waiting" ? "mode.deliveryWaiting" : "mode.delivering");
  if (state.find) return t("mode.finding");
  if (state.sentry && state.sentry.phase !== "paused") return t("mode.sentry", { phase: t(`sentry.phase.${state.sentry.phase}`) });
  if (state.cute?.state === "playing") return t("mode.cute");
  if (tp.sent[0] || tp.sent[1]) return t("mode.driving");
  if (st?.shelf && (st.command || state.shelf_move)) return t("mode.movingShelf");
  if (state.shelf_move) return t("mode.fetchingShelf");
  if (st?.command) return t("mode.navigating");
  if (st?.shelf) return t("mode.carrying");
  if (isCharging(st?.power)) return t("mode.charging");
  return t("mode.idle");
}
