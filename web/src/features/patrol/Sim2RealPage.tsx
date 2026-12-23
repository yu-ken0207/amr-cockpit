import { useEffect, useMemo, useState } from "react";
import type { NoteCode, PatrolRun, Sim2RealGap, Sim2RealInfo, Sim2RealReport } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useToast } from "../../ui/Toast";
import { usePatrol } from "./patrolState";
import styles from "./sim2real.module.css";
import { Hint } from "../../ui/Hint";

const POLL_MS = 1500;
const BRIGHT_APART = 0.3; // the photos' brightness this far apart (as a share): the looks are not comparable

/**
 * A twin's run of a route set against the real robot's (docs/sim2real.md): the lidar, the looks along the
 * way and at the stops, and how each stop was reached, each against a ruler (another real run of the route).
 */
export function Sim2RealPage() {
  const { t, lang, note } = useI18n();
  const toast = useToast();
  const { routes, runs } = usePatrol();
  const [info, setInfo] = useState<Sim2RealInfo | null>(null);
  const [routeId, setRouteId] = useState("");
  const [real, setReal] = useState("");
  const [ruler, setRuler] = useState("");
  const [twin, setTwin] = useState("");
  const [report, setReport] = useState<Sim2RealReport | null>(null);
  useEffect(() => { void api.sim2real().then((v) => { setInfo(v); if (v?.reports[0]) setReport(v.reports[0]); }); }, []);

  const done = (r: PatrolRun) => r.outcome === "completed" && !r.trial;
  const twinRuns = (info?.twin_runs ?? []).filter((r) => r.outcome === "completed"); // a twin's trial run drives the route as any
  const withTwin = routes.filter((r) => twinRuns.some((x) => x.route === r.id));
  const route = withTwin.find((r) => r.id === routeId) ?? withTwin[0];
  const realRuns = useMemo(() => runs.filter((r) => r.route === route?.id && done(r)).sort((a, b) => b.started - a.started),
    [runs, route?.id]);
  const twins = twinRuns.filter((r) => r.route === route?.id).sort((a, b) => b.started - a.started);
  useEffect(() => { // the latest real run, the one before it as the ruler, the latest twin run
    setReal((v) => (realRuns.some((r) => r.id === v) ? v : realRuns[0]?.id ?? ""));
    setRuler((v) => (realRuns.some((r) => r.id === v) ? v : realRuns[1]?.id ?? ""));
    setTwin((v) => (twins.some((r) => r.id === v) ? v : twins[0]?.id ?? ""));
  }, [realRuns, twins]);
  useEffect(() => { // a report being made: ask again until it is done
    if (report?.status !== "working") return;
    const id = window.setTimeout(() => void api.sim2realReport(report.id).then((r) => r && setReport(r)), POLL_MS);
    return () => window.clearTimeout(id);
  }, [report]);

  const fmt = (s: number) => new Date(s * 1000).toLocaleString(lang, { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
  const start = async () => {
    try {
      const r = await fetch("api/sim2real", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ real, twin, ruler }) });
      const body = await r.json();
      if (!r.ok) { toast(note({ code: body.detail as NoteCode, params: {} }), true); return; }
      setReport(body as Sim2RealReport);
    } catch {
      toast(t("s2r.failed"), true);
    }
  };

  if (info && !info.twin) {
    return <div className={styles.page}><p className={styles.hint}>{t("s2r.noTwin")}</p></div>;
  }
  return (
    <div className={styles.page}>
      <Hint className={styles.hint} more={t("s2r.intro.more")}>{t("s2r.intro")}</Hint>
      {!route ? <p className={styles.hint}>{t("s2r.noRuns")}</p> : (
        <div className={styles.controls}>
          {withTwin.length > 1 && (
            <label className={styles.pick}>{t("s2r.route")}
              <select className="field" value={route.id} onChange={(e) => setRouteId(e.target.value)}>
                {withTwin.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
              </select>
            </label>
          )}
          {([["s2r.real", real, setReal, realRuns], ["s2r.twin", twin, setTwin, twins], ["s2r.ruler", ruler, setRuler, realRuns]] as const)
            .map(([label, value, set, list]) => (
              <label key={label} className={styles.pick}>{t(label)}
                <select className="field" value={value} onChange={(e) => set(e.target.value)}>
                  {list.map((r) => <option key={r.id} value={r.id}>{fmt(r.started)}</option>)}
                </select>
              </label>
            ))}
          <button className="btn primary" disabled={!real || !twin || !ruler || real === ruler || report?.status === "working"}
            onClick={() => void start()}>{t(report?.status === "working" ? "s2r.working" : "s2r.start")}</button>
        </div>
      )}
      {info && info.reports.length > 1 && (
        <label className={styles.pick}>{t("s2r.earlier")}
          <select className="field" value={report?.id ?? ""} onChange={(e) => {
            const r = info.reports.find((x) => x.id === e.target.value);
            if (r) setReport(r);
          }}>
            {info.reports.map((r) => <option key={r.id} value={r.id}>{r.name}{t("sep")}{fmt(r.made)}</option>)}
          </select>
        </label>
      )}
      {report && <ReportView r={report} fmt={fmt} />}
    </div>
  );
}

function Ratio({ g, label }: { g: Sim2RealGap | null | undefined; label: string }) {
  const { t } = useI18n();
  const pct = (v: number) => `${(v * 100).toFixed(v < 0.01 ? 2 : 1)}%`;
  return (
    <div className={styles.card}>
      <div className={styles.cardHead}>{label}</div>
      {g ? (
        <>
          <div className={`${styles.big} ${g.ratio != null && g.ratio <= 1.5 ? styles.good : g.ratio != null ? styles.bad : ""}`}>
            {g.ratio != null ? g.ratio.toFixed(2) : "—"}
          </div>
          <div className={styles.small}>{t("s2r.ratioLine", { twin: pct(g.twin), ruler: pct(g.ruler) })}</div>
          {g.ratio == null && <div className={styles.small}>{t("s2r.noRuler")}</div>}
        </>
      ) : <div className={styles.small}>{t("s2r.notMeasured")}</div>}
    </div>
  );
}

function ReportView({ r, fmt }: { r: Sim2RealReport; fmt: (s: number) => string }) {
  const { t } = useI18n();
  if (r.status === "working") return <p className={styles.hint}>{t("s2r.working")}</p>;
  if (r.status === "failed") return <p className={styles.warn}>{t("s2r.failedWith", { note: r.note })}</p>;
  const [bReal, bTwin, bRuler] = r.brightness;
  const apart = (b: number | null | undefined) => bReal != null && b != null && Math.abs(b - bReal) / Math.max(bReal, 1) > BRIGHT_APART;
  const secs = (v: number | null | undefined) => (v == null ? "—" : `${Math.round(v)} s`);
  const realPhoto = (name: string | null | undefined) => (name ? api.patrolPhoto(r.real, name) : null);
  const rulerPhoto = (name: string | null | undefined) => (name ? api.patrolPhoto(r.ruler, name) : null);
  const twinPhoto = (name: string | null | undefined) => (name ? api.twinPhoto(r.twin, name) : null);
  return (
    <>
      <div className={styles.small}>
        {t("s2r.runs", { real: fmt(r.started[0] ?? 0), twin: fmt(r.started[1] ?? 0), ruler: fmt(r.started[2] ?? 0) })}
      </div>
      {(apart(bTwin) || apart(bRuler)) && (
        <p className={styles.warn}>{t("s2r.brightApart", { real: Math.round(bReal ?? 0), twin: Math.round(bTwin ?? 0), ruler: Math.round(bRuler ?? 0) })}</p>
      )}
      <div className={styles.cards}>
        <Ratio g={r.lidar} label={t("s2r.lidar")} />
        <Ratio g={r.look} label={t("s2r.look", { n: r.look_pairs })} />
        <div className={styles.card}>
          <div className={styles.cardHead}>{t("s2r.time")}</div>
          <div className={styles.big}>{secs(r.duration_s[1])}</div>
          <div className={styles.small}>{t("s2r.timeLine", { real: secs(r.duration_s[0]), ruler: secs(r.duration_s[2]) })}</div>
          <div className={styles.small}>{t("s2r.distLine", { real: r.distance_m[0] ?? 0, twin: r.distance_m[1] ?? 0, ruler: r.distance_m[2] ?? 0 })}</div>
        </div>
      </div>
      <Hint className={styles.small} more={t("s2r.ratioHint.more")}>{t("s2r.ratioHint")}</Hint>

      <img className={styles.map} src={api.sim2realMap(r.id)} alt={t("s2r.map")} />
      <div className={styles.legend}>
        <span><i style={{ background: "#286ee6" }} />{t("s2r.legend.real")}</span>
        <span><i style={{ background: "#f08c1e" }} />{t("s2r.legend.twin")}</span>
        <span><i style={{ border: "3px solid #dc2828" }} />{t("s2r.legend.twinOnly")}</span>
        <span><i style={{ border: "3px solid #2850e6" }} />{t("s2r.legend.realOnly")}</span>
        <span><i style={{ border: "3px solid #963cc8", borderRadius: 6 }} />{t("s2r.legend.look")}</span>
      </div>

      <div className={styles.secHead}>{t("s2r.stops")}</div>
      <div className={styles.scroller}>
        <table className={styles.table}>
          <thead>
            <tr>
              <th>{t("s2r.col.stop")}</th><th>{t("s2r.col.arrived")}</th><th>{t("s2r.col.pose")}</th>
              <th>{t("s2r.col.heading")}</th><th>{t("s2r.col.look")}</th><th>{t("s2r.col.sharp")}</th><th>{t("s2r.col.photos")}</th>
            </tr>
          </thead>
          <tbody>
            {r.stops.map((s, k) => (
              <tr key={s.id}>
                <td>{k + 1}. {s.name}</td>
                <td className={styles.num}>{s.arrived_s.map(secs).join(" / ")}</td>
                <td className={styles.num}>{s.pose_m.map((v) => (v == null ? "—" : `${Math.round(v * 100)} cm`)).join(" / ")}</td>
                <td className={styles.num}>{s.heading_deg.map((v) => (v == null ? "—" : `${v.toFixed(1)}°`)).join(" / ")}</td>
                <td className={styles.num}>{s.look ? `${(s.look.twin * 100).toFixed(1)}% / ${(s.look.ruler * 100).toFixed(1)}%` : "—"}</td>
                <td className={styles.num}>{s.sharp.length ? s.sharp.map((v) => (v == null ? "—" : v.toFixed(2))).join(" / ") : "—"}</td>
                <td>
                  <div className={styles.pair}>
                    {[[realPhoto(s.photos[0]), "s2r.photo.real"], [twinPhoto(s.photos[1]), "s2r.photo.twin"], [rulerPhoto(s.photos[2]), "s2r.photo.ruler"]]
                      .map(([src, label]) => src && (
                        <figure key={label}><a href={src} target="_blank" rel="noreferrer"><img src={src} alt={t(label as "s2r.photo.real")} loading="lazy" /></a>{t(label as "s2r.photo.real")}</figure>
                      ))}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className={styles.small}>{t("s2r.stopsHint")}</div>

      <div className={styles.secHead}>{t("s2r.places")}</div>
      <div className={styles.places}>
        {r.places.map((p, k) => (
          <div key={k} className={styles.place}>
            <div className={styles.placeText}>
              {t(`s2r.place.${p.kind}`, { size: p.kind === "look" ? `${Math.round(p.size * 100)}%` : `${p.size.toFixed(2)} m` })}
              <div className={styles.small}>({p.x.toFixed(1)}, {p.y.toFixed(1)})</div>
            </div>
            {p.kind === "look" && p.photos.length === 2 && (
              <div className={styles.pair}>
                <figure><img src={realPhoto(p.photos[0])!} alt={t("s2r.photo.real")} loading="lazy" />{t("s2r.photo.real")}</figure>
                <figure><img src={twinPhoto(p.photos[1])!} alt={t("s2r.photo.twin")} loading="lazy" />{t("s2r.photo.twin")}</figure>
              </div>
            )}
          </div>
        ))}
      </div>
    </>
  );
}
