import { useRobot } from "../../state/robot";

/** The cockpit's own time in seconds: a phone's clock may be off by more than the seconds counted here. */
export const useNow = () => useRobot().state?.at ?? Date.now() / 1000;

/** Seconds left, as m:ss. */
export const left = (until: number, now: number) => {
  const s = Math.max(0, Math.round(until - now));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};
