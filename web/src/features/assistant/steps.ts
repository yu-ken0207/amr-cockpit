import type { AssistantStep, Note } from "../../api/protocol";
import type { UiKey } from "../../i18n";

type T = (k: UiKey, p?: Record<string, string | number>) => string;

/** One step of a plan, in words. */
export function stepText(s: AssistantStep, t: T): string {
  if (s.do === "point" && !s.name) return t("assistant.step.pointBare");
  if (s.do === "turn" && !s.place) return t(s.degrees && s.degrees < 0 ? "assistant.step.turnRight" : "assistant.step.turnLeft", { degrees: Math.abs(Math.round(s.degrees ?? 0)) });
  if (s.do === "lights") return t(s.on === false ? "assistant.step.lightsOff" : "assistant.step.lightsOn", { which: t(s.light === "back" ? "assistant.light.back" : "assistant.light.front") });
  if (s.do === "records") return t("assistant.step.records", {
    about: t(`assistant.about.${s.about ?? "patrols"}` as UiKey), span: s.date ?? t(`assistant.span.${s.span ?? "last_7_days"}` as UiKey),
  });
  return t(`assistant.step.${s.do === "point" ? "goto" : s.do}` as UiKey, {
    name: s.name || s.place || s.route || s.shelf || s.action || "", text: s.text ?? "", seconds: s.seconds ?? 0,
    question: s.question ?? "", shelf: s.shelf ?? "",
  });
}

const OWN = ["taken_over", "estop", "cancelled", "low_battery", "max_steps", "max_asks", "max_minutes", "model_failed",
  "bad_answer", "unknown_place", "no_model", "blocked", "unreachable", "stuck", "keep_out", "battery_low", "no_camera",
  "robot_error", "no_answer", "not_supported", "no_channel", "timeout", "on_dock", "interrupted"];

/** Why a plan (or a fleet task, which runs as one) stopped or failed, in words: its own reasons, else a note code. */
export function whyText(why: string, t: (k: UiKey) => string, note: (n: Note) => string): string {
  if (OWN.includes(why)) return t(`assistant.why.${why}` as UiKey);
  return note({ code: why } as Note) || why;
}
