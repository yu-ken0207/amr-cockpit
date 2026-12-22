import type { ChangedSetting, SentryAreaOnce } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { changedLines } from "./changed";

/** Under a running mode: what is different this time only. Nothing when it runs as set. */
export function ThisTime({ changed, areas = [], className }: { changed: ChangedSetting[]; areas?: SentryAreaOnce[]; className?: string }) {
  const { t } = useI18n();
  const lines = changedLines(changed, areas, t);
  return lines.length ? <div className={className}>{t("changed.title", { what: lines.join(t("changed.sep")) })}</div> : null;
}
