import type { AssistantStep, ChangedSetting, SentryAreaOnce } from "../../api/protocol";
import type { UiKey } from "../../i18n";

type T = (k: UiKey, p?: Record<string, string | number>) => string;

function value(key: string, v: ChangedSetting["was"], t: T): string {
  if (typeof v === "boolean") return t(v ? "changed.on" : "changed.off");
  if (key === "after") return t(`guide.after.${v}` as UiKey);
  if (typeof v !== "number") return v ? `「${v}」` : t("changed.usual");
  if (key.endsWith("_min")) return t("changed.min", { n: v });
  if (key.endsWith("_m")) return t("changed.m", { n: v });
  return v >= 60 && v % 30 === 0 ? t("changed.min", { n: v / 60 }) : t("changed.s", { n: v });
}

/** What is different about a mode for this run only, each with what it is otherwise (docs/assistant.md). */
export function changedLines(changed: ChangedSetting[], areas: SentryAreaOnce[], t: T): string[] {
  return [
    ...areas.map((a) => t("changed.area", { name: a.name || a.place, n: a.every_min })),
    ...changed.map((c) => t("changed.line", { what: t(`changed.${c.key}` as UiKey), now: value(c.key, c.now, t), was: value(c.key, c.was ?? null, t) })),
  ];
}

/** What a step of a plan would change about its mode, before it runs: seen before Start is pressed. */
export function plannedLines(change: AssistantStep["change"], t: T): string[] {
  const { areas = [], ...rest } = change as { areas?: SentryAreaOnce[] } & Record<string, ChangedSetting["was"]>;
  return [...changedLines([], areas, t),
    ...Object.entries(rest).map(([k, v]) => t("changed.planned", { what: t(`changed.${k}` as UiKey), now: value(k, v, t) }))];
}
