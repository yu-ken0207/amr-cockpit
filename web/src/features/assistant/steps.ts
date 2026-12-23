import type { AssistantStep, Note, OrderWhen } from "../../api/protocol";
import { plannedLines } from "../status/changed";
import type { Lang, UiKey } from "../../i18n";

type T = (k: UiKey, p?: Record<string, string | number>) => string;

/** When a standing order is carried out, in words. */
export function orderWhen(w: OrderWhen, t: T, lang: Lang): string {
  if (w.kind === "battery") return t("orders.when.battery", { n: w.below ?? 0 });
  if (w.kind === "person") return t(w.hours === "after_hours" ? "orders.when.personLate" : "orders.when.person");
  const at = (w.times ?? []).join(", ");
  if (w.date) return t("orders.when.date", { date: w.date, at });
  const days = [...new Set(w.days ?? [])].sort();
  if (days.length === 7 || days.length === 0) return t("orders.when.daily", { at });
  const name = (d: number) => new Date(2024, 0, 1 + d).toLocaleDateString(lang, { weekday: "short" }); // 1 January 2024: a Monday
  return t("orders.when.days", { days: days.join() === "0,1,2,3,4" ? `${name(0)}–${name(4)}` : days.map(name).join(", "), at });
}

/** One step of a plan, in words, with what it changes for this time only. */
export function stepText(s: AssistantStep, t: T, lang: Lang = "en"): string {
  const lines = plannedLines(s.change ?? {}, t);
  return bare(s, t, lang) + (lines.length ? ` ${t("assistant.step.changed", { what: lines.join(t("changed.sep")) })}` : "");
}

function bare(s: AssistantStep, t: T, lang: Lang): string {
  if (s.do === "order" && s.when) return t(s.once ? "assistant.step.orderOnce" : "assistant.step.order", {
    when: orderWhen(s.when, t, lang), then: (s.then ?? []).map((x) => stepText(x, t, lang)).join(t("changed.sep")) });
  if (s.do === "point" && !s.name) return t("assistant.step.pointBare");
  if (s.do === "turn" && !s.place) return t(s.degrees && s.degrees < 0 ? "assistant.step.turnRight" : "assistant.step.turnLeft", { degrees: Math.abs(Math.round(s.degrees ?? 0)) });
  if (s.do === "lights") return t(s.on === false ? "assistant.step.lightsOff" : "assistant.step.lightsOn", { which: t(s.light === "back" ? "assistant.light.back" : "assistant.light.front") });
  const when = [s.start ? t("assistant.when.from", { at: s.start }) : s.do === "sentry" ? t("assistant.when.now") : "",
    s.until ? t("assistant.when.until", { at: s.until }) : ""].filter(Boolean).join(" ");
  if (s.do === "find") return t("assistant.step.find", { what: s.what ?? "", where: s.name || t("assistant.everyPlace") });
  if (s.do === "deliver") return t("assistant.step.deliver", { shelf: s.shelf_name || s.shelf || "", name: s.name || s.place || "" });
  if (s.do === "sentry") return t("assistant.step.sentry", { when });
  if (s.do === "guard") return t("assistant.step.guard", { name: s.name || t("assistant.dock"), when: when && ` ${when}` });
  if (s.do === "records") return t("assistant.step.records", {
    about: t(`assistant.about.${s.about ?? "patrols"}` as UiKey), span: s.date ?? t(`assistant.span.${s.span ?? "last_7_days"}` as UiKey),
  });
  return t(`assistant.step.${s.do === "point" ? "goto" : s.do}` as UiKey, {
    name: s.name || s.place || s.route || s.shelf || s.action || "", text: s.text ?? "", seconds: s.seconds ?? 0,
    question: s.question ?? "", shelf: s.shelf_name || s.shelf || "",
  });
}

const OWN = ["taken_over", "estop", "cancelled", "low_battery", "max_steps", "max_asks", "max_minutes", "model_failed",
  "bad_answer", "unknown_place", "no_model", "blocked", "unreachable", "stuck", "keep_out", "battery_low", "no_camera",
  "robot_error", "no_answer", "no_start", "not_supported", "shelf_place", "shelf_there", "shelf_not_docked", "shelf_not_set_down", "shelf_not_there", "shelf_under", "no_channel", "timeout", "on_dock", "interrupted", "busy", "lost", "nobody", "not_changeable", "bad_order"];

/** Why a plan (or a fleet task, which runs as one) stopped or failed, in words: its own reasons, else a note code. */
export function whyText(why: string, t: (k: UiKey) => string, note: (n: Note) => string): string {
  if (OWN.includes(why)) return t(`assistant.why.${why}` as UiKey);
  return note({ code: why } as Note) || why;
}
