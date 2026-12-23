import { useState } from "react";
import { useI18n } from "../../i18n";
import { useToast } from "../../ui/Toast";

/** Reports to hand on (docs/reports.md): a sentry night, a patrol run or a span of days, as PDF or CSV. */

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

/** The night a moment belongs to: noon to noon, dated by its first day (as the server counts it). */
export const nightOf = (t: number) => iso(new Date((t - 12 * 3600) * 1000));

/** Fetches a report and saves it; says why when it cannot be made. Returns false when it failed. */
export async function download(path: string, say: (text: string) => void, t: (k: "report.extra" | "report.failed") => string): Promise<boolean> {
  try {
    const r = await fetch(`api/reports/${path}`);
    if (!r.ok) {
      const body = await r.json().catch(() => ({}));
      say(body?.detail === "report_extra" ? t("report.extra") : t("report.failed"));
      return false;
    }
    const name = /filename="([^"]+)"/.exec(r.headers.get("Content-Disposition") ?? "")?.[1] ?? path.replace(/\//g, "-");
    const url = URL.createObjectURL(await r.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
    return true;
  } catch {
    say(t("report.failed"));
    return false;
  }
}

/** A label and its PDF and CSV buttons, for one report (path without the extension, e.g. "night/2026-12-21"). */
export function ReportButtons({ path, label }: { path: string; label: string }) {
  const { t } = useI18n();
  const toast = useToast();
  const [busy, setBusy] = useState<"" | "pdf" | "csv">("");
  const get = (kind: "pdf" | "csv") => {
    if (busy) return;
    setBusy(kind);
    const [base, query] = path.split("?");
    void download(`${base}.${kind}${query ? `?${query}` : ""}`, (m) => toast(m, true), t).finally(() => setBusy(""));
  };
  return (
    <div className="row" style={{ gap: 8, alignItems: "center", flexWrap: "wrap", marginTop: 8 }}>
      <span style={{ fontSize: 15, color: "var(--ink-2)" }}>{label}</span>
      <button className="btn" disabled={!!busy} onClick={() => get("pdf")}>{busy === "pdf" ? t("report.making") : t("report.pdf")}</button>
      <button className="btn" disabled={!!busy} onClick={() => get("csv")}>{busy === "csv" ? t("report.making") : t("report.csv")}</button>
    </div>
  );
}

/** A span of days: from and to (both included), then PDF or CSV. With `onClose` it is open, on one line, and that puts it away. */
export function PeriodReport({ onClose }: { onClose?: () => void }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(!!onClose);
  const today = new Date();
  const [to, setTo] = useState(iso(new Date(today.getTime() - 86400_000)));
  const [from, setFrom] = useState(iso(new Date(today.getTime() - 30 * 86400_000)));
  const ok = from && to && from <= to;
  if (!open) {
    return <button className="btn" style={{ width: "100%", marginBottom: 8 }} onClick={() => setOpen(true)}>{t("report.period")}</button>;
  }
  if (onClose) {
    return (
      <div className="glass" style={{ display: "flex", flexWrap: "wrap", gap: 12, alignItems: "center", padding: "8px 14px", fontSize: 16 }}>
        <label>{t("report.from")} <input className="field" type="date" value={from} max={to} onChange={(e) => setFrom(e.target.value)} /></label>
        <label>{t("report.to")} <input className="field" type="date" value={to} min={from} onChange={(e) => setTo(e.target.value)} /></label>
        {ok && <ReportButtons path={`period?from=${from}&to=${to}`} label="" />}
        <button className="btn" style={{ marginLeft: "auto" }} onClick={onClose}>{t("report.close")}</button>
      </div>
    );
  }
  return (
    <div style={{ border: "1px solid var(--edge)", borderRadius: 12, padding: 10, marginBottom: 8 }}>
      <div className="row" style={{ justifyContent: "space-between", alignItems: "center" }}>
        <b style={{ fontSize: 17 }}>{t("report.period")}</b>
        <button className="btn" onClick={() => setOpen(false)}>{t("report.close")}</button>
      </div>
      <label style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 8, fontSize: 16 }}>
        {t("report.from")} <input type="date" value={from} max={to} onChange={(e) => setFrom(e.target.value)} />
      </label>
      <label style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 6, fontSize: 16 }}>
        {t("report.to")} <input type="date" value={to} min={from} onChange={(e) => setTo(e.target.value)} />
      </label>
      {ok && <ReportButtons path={`period?from=${from}&to=${to}`} label="" />}
    </div>
  );
}
