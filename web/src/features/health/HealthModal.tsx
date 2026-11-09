import { useEffect, useRef, useState, type PointerEvent } from "react";
import type { HealthDoc, HealthPoint } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useFeature } from "../../state/robot";
import { batteryPath, runs, ticks, xOf } from "./chart";
import styles from "./health.module.css";

const RANGES = [24, 24 * 7, 24 * 30] as const;
const PLOT_H = 150, PAD_T = 10, STRIP_H = 14, STRIP_GAP = 6, AXIS_H = 22, LABEL_W = 64;

/** How the robot has been: availability, battery over time, when it was out of reach, had errors or patrolled,
 *  and the errors that keep coming back. */
export function HealthModal({ onClose }: { onClose: () => void }) {
  const { t, lang, pick } = useI18n();
  const hasBattery = useFeature("battery");
  const [hours, setHours] = useState<number>(24);
  const [doc, setDoc] = useState<HealthDoc | null>(null);
  const [loading, setLoading] = useState(true);
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(800);
  const [hover, setHover] = useState<HealthPoint | null>(null);

  useEffect(() => {
    let live = true;
    setLoading(true);
    void api.health(hours).then((d) => { if (live) { setDoc(d); setLoading(false); } });
    return () => { live = false; };
  }, [hours]);
  const hasChart = !!doc && doc.samples > 0;
  useEffect(() => { // the chart is there once something is recorded
    const el = box.current;
    if (!el) return;
    setWidth(Math.max(240, el.clientWidth));
    const ro = new ResizeObserver(() => setWidth(Math.max(240, el.clientWidth)));
    ro.observe(el);
    return () => ro.disconnect();
  }, [hasChart]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose]);

  const fmtTime = (s: number, withDate = hours > 24) =>
    new Date(s * 1000).toLocaleString(lang, withDate
      ? { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }
      : { hour: "2-digit", minute: "2-digit" });
  const fmtTick = (s: number) => hours > 48
    ? new Date(s * 1000).toLocaleDateString(lang, { month: "numeric", day: "numeric" })
    : fmtTime(s, false);
  const pct = (v: number) => `${(v * 100).toFixed(v >= 0.995 || v <= 0.005 ? 0 : 1)}%`;

  const plotW = Math.max(100, width - LABEL_W);
  const strips: { key: string; label: string; holds: (p: HealthPoint) => boolean; cls: string }[] = [
    // any part of a step: a minute's outage or error still shows on a month
    { key: "down", label: t("health.strip.down"), holds: (p) => p.up < 1, cls: styles.down! },
    { key: "error", label: t("health.strip.error"), holds: (p) => p.error > 0, cls: styles.err! },
    { key: "patrol", label: t("health.strip.patrol"), holds: (p) => p.patrol > 0, cls: styles.patrol! },
  ];
  const plotTop = hasBattery ? PAD_T + PLOT_H + 10 : PAD_T;
  const svgH = plotTop + strips.length * (STRIP_H + STRIP_GAP) + AXIS_H;

  const move = (e: PointerEvent<SVGSVGElement>) => {
    if (!doc || !doc.points.length) return;
    const r = e.currentTarget.getBoundingClientRect();
    const x = e.clientX - r.left - LABEL_W;
    const at = doc.since + (x / plotW) * (doc.until - doc.since);
    let best = doc.points[0]!;
    for (const p of doc.points) if (Math.abs(p.t + doc.step / 2 - at) < Math.abs(best.t + doc.step / 2 - at)) best = p;
    setHover(Math.abs(best.t + doc.step / 2 - at) <= doc.step * 2 ? best : null);
  };

  const watched = doc ? (doc.samples / 60) : 0;
  return (
    <div className={styles.modal} onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`glass ${styles.panel}`} role="dialog" aria-label={t("health.title")}>
        <header className={styles.head}>
          <h2>{t("health.title")}</h2>
          <div className={styles.seg} role="radiogroup" aria-label={t("health.range")}>
            {RANGES.map((h) => (
              <button key={h} role="radio" aria-checked={hours === h} className={hours === h ? styles.on : ""}
                onClick={() => setHours(h)}>{t(h === 24 ? "health.range.day" : h === 168 ? "health.range.week" : "health.range.month")}</button>
            ))}
          </div>
          <div className={styles.spacer} />
          <button className="btn" onClick={onClose}>{t("map.close")}</button>
        </header>
        <div className={`${styles.body} ${loading && doc ? styles.reloading : ""}`}>
          {doc && doc.samples === 0 && <p className={styles.empty}>{t("health.empty")}</p>}
          {doc && doc.samples > 0 && (
            <>
              <div className={styles.tiles}>
                <div className={styles.tile}>
                  <b className="num">{doc.up_share == null ? "--" : pct(doc.up_share)}</b>
                  <span>{t("health.up")}</span>
                  <small>{t("health.watched", { h: watched.toFixed(watched < 10 ? 1 : 0) })}</small>
                </div>
                <div className={styles.tile}>
                  <b className="num">{(doc.patrol_minutes / 60).toFixed(1)}</b>
                  <span>{t("health.patrolHours")}</span>
                </div>
                {hasBattery && (
                  <div className={styles.tile}>
                    <b className="num">{doc.battery_low == null ? "--" : `${doc.battery_low}%`}</b>
                    <span>{t("health.batteryLow")}</span>
                  </div>
                )}
                <div className={styles.tile}>
                  <b className="num">{doc.errors.reduce((n, e) => n + e.times, 0)}</b>
                  <span>{t("health.errors")}</span>
                  <small>{t("health.errorKinds", { n: doc.errors.length })}</small>
                </div>
              </div>

              <section className={styles.chartCard}>
                <h3>{hasBattery ? t("health.chart.battery") : t("health.chart.states")}</h3>
                {hasBattery && (
                  <div className={styles.legend}>
                    <span><i className={styles.keyLine} />{t("health.legend.battery")}</span>
                    <span><i className={styles.keyBand} />{t("health.legend.charging")}</span>
                  </div>
                )}
                <div ref={box} className={styles.chartBox}>
                  <svg width={width} height={svgH} onPointerMove={move} onPointerLeave={() => setHover(null)}
                    role="img" aria-label={t("health.chart.aria")}>
                    <g transform={`translate(${LABEL_W},0)`}>
                      {hasBattery && (
                        <>
                          {runs(doc.points, (p) => p.charging >= 0.5, doc.since, doc.until, doc.step, plotW).map(([a, b]) => (
                            <rect key={`c${a}`} className={styles.band} x={a} y={PAD_T} width={Math.max(1, b - a)} height={PLOT_H} />
                          ))}
                          {[0, 50, 100].map((v) => (
                            <line key={v} className={styles.grid} x1={0} x2={plotW} y1={PAD_T + PLOT_H - (v / 100) * PLOT_H}
                              y2={PAD_T + PLOT_H - (v / 100) * PLOT_H} />
                          ))}
                          <path className={styles.battery} transform={`translate(0,${PAD_T})`}
                            d={batteryPath(doc.points, doc.since, doc.until, doc.step, plotW, PLOT_H)} />
                        </>
                      )}
                      {strips.map((s, i) => {
                        const y = plotTop + i * (STRIP_H + STRIP_GAP);
                        return (
                          <g key={s.key}>
                            <rect className={styles.track} x={0} y={y} width={plotW} height={STRIP_H} rx={3} />
                            {runs(doc.points, s.holds, doc.since, doc.until, doc.step, plotW).map(([a, b]) => (
                              <rect key={a} className={s.cls} x={a} y={y} width={Math.max(2, b - a)} height={STRIP_H} rx={3} />
                            ))}
                          </g>
                        );
                      })}
                      {ticks(doc.since, doc.until, Math.max(2, Math.floor(plotW / 110))).map((tk) => {
                        const x = xOf(tk, doc.since, doc.until, plotW);
                        return <text key={tk} className={styles.tick} x={x} y={svgH - 6} textAnchor="middle">{fmtTick(tk)}</text>;
                      })}
                      {hover && (
                        <line className={styles.cross} x1={xOf(hover.t + doc.step / 2, doc.since, doc.until, plotW)}
                          x2={xOf(hover.t + doc.step / 2, doc.since, doc.until, plotW)} y1={0} y2={svgH - AXIS_H} />
                      )}
                    </g>
                    {hasBattery && [0, 50, 100].map((v) => (
                      <text key={v} className={styles.yTick} x={LABEL_W - 8} y={PAD_T + PLOT_H - (v / 100) * PLOT_H + 4} textAnchor="end">{v}%</text>
                    ))}
                    {strips.map((s, i) => (
                      <text key={s.key} className={styles.stripLabel} x={LABEL_W - 8}
                        y={plotTop + i * (STRIP_H + STRIP_GAP) + STRIP_H - 3} textAnchor="end">{s.label}</text>
                    ))}
                  </svg>
                  {hover && (
                    <div className={styles.tip} style={{ left: Math.min(width - 190, LABEL_W + xOf(hover.t + doc.step / 2, doc.since, doc.until, plotW) + 10) }}>
                      {hasBattery && <b className="num">{hover.battery == null ? "--" : `${hover.battery}%`}</b>}
                      <span>{fmtTime(hover.t, true)}</span>
                      {hover.up < 1 && <span className={styles.tipDown}>{t("health.strip.down")}</span>}
                      {hover.error > 0 && <span>{t("health.strip.error")}</span>}
                      {hover.patrol > 0 && <span>{t("health.strip.patrol")}</span>}
                      {hover.charging >= 0.5 && <span>{t("health.legend.charging")}</span>}
                    </div>
                  )}
                </div>
              </section>

              {doc.errors.length > 0 && (
                <section className={styles.listCard}>
                  <h3>{t("health.recurring")}</h3>
                  <table className={styles.table}>
                    <thead><tr><th>{t("health.col.code")}</th><th>{t("health.col.what")}</th><th>{t("health.col.times")}</th><th>{t("health.col.last")}</th></tr></thead>
                    <tbody>
                      {doc.errors.map((e) => (
                        <tr key={e.code}>
                          <td className="num">{e.code}</td>
                          <td>{pick(e.texts) || "—"}</td>
                          <td className="num">{e.times}</td>
                          <td className="num">{fmtTime(e.last, true)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </section>
              )}

              <section className={styles.listCard}>
                <h3>{t("health.events")}</h3>
                <ul className={styles.events}>
                  {doc.events.slice(0, 60).map((e, i) => (
                    <li key={`${e.t}-${i}`}>
                      <span className={`num ${styles.when}`}>{fmtTime(e.t, true)}</span>
                      <span className={styles.what}>
                        <i className={`${styles.mark} ${styles[`mark_${e.kind}`] ?? ""}`} />{t(`health.ev.${e.kind}` as const)}
                      </span>
                      {e.codes.length > 0 && <span className="dim">{e.codes.map((c) => pick(e.texts[String(c)] ?? {}) || c).join("、")}</span>}
                      {e.battery != null && <span className="dim num">{e.battery}%</span>}
                    </li>
                  ))}
                </ul>
              </section>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
