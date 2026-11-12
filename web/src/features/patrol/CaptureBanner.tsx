import type { CaptureSeriesLive } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { useLink, useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import styles from "./patrol.module.css";

/** An auto re-shoot's round and how much is photographed clearly so far. */
export function useSeriesLine(): (c: CaptureSeriesLive) => string {
  const { t } = useI18n();
  return (c) => `${c.round === 0 ? t("capture.series.first") : t("capture.series.round", { k: c.round, n: c.rounds })}`
    + ` · ${t("capture.series.share", { pct: c.share == null ? "?" : Math.round(c.share * 100), target: Math.round(c.target * 100) })}`;
}

/** While a capture runs: what it is doing, how much it has kept, and a way to end it; for an auto re-shoot, between
 * its runs too. Replaces the navigation banner. */
export function CaptureBanner() {
  const { t } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { state } = useRobot();
  const line = useSeriesLine();
  const c = state?.capture;
  const series = state?.capture_series;
  if (!c && !series) return null;
  const left = c?.eta ? Math.max(0, Math.round((c.eta - (state?.at ?? Date.now() / 1000)) / 60)) : null;
  return (
    <div className={`glass ${styles.banner}`} role="status">
      <div className={styles.bannerHead}>
        <span className={styles.live} />
        {series ? t("capture.series.title", { name: series.name }) : t("capture.banner.title", { name: c?.name ?? "" })}
      </div>
      {series && <div className={styles.nowLine}>{line(series)}</div>}
      {c ? (
        <div className={styles.nowLine}>
          {t(`capture.phase.${c.phase}`)}
          <em> · {t("capture.banner.line", { n: c.photos, gb: (c.bytes / 1e9).toFixed(2), a: c.spins_done, b: c.spins_planned })}</em>
          {left != null && <em> · {t("capture.banner.eta", { m: left })}</em>}
          {c.dropped > 0 && <span className={styles.found}>{t("capture.banner.dropped", { n: c.dropped })}</span>}
        </div>
      ) : series && (
        <div className={styles.nowLine}>{t(`capture.series.phase.${series.phase}`, { b: series.battery ?? "?", to: series.charge_to ?? "?" })}</div>
      )}
      <div className={styles.acts}>
        <button className={`btn ${styles.danger}`} disabled={c?.phase === "working_out" || (!c && series?.phase === "working_out")}
          onClick={() => { if (!link.act({ t: "capture_stop" })) toast(t("toast.someoneElse"), true); }}>{t("capture.stop")}</button>
      </div>
    </div>
  );
}
