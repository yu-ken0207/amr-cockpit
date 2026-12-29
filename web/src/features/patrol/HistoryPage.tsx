import { useMemo, useState } from "react";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { cellOf } from "./history";
import { outcomeOf } from "./logic";
import styles from "./history.module.css";
import { usePatrol } from "./patrolState";

const COLUMNS = 21; // runs shown, newest first

type When = "all" | "night" | "day";
const isNight = (t: number) => { const h = new Date(t * 1000).getHours(); return h >= 18 || h < 6; };

/**
 * The same stops over time: one row a stop, one column a run, newest first. A stop that was skipped, judged
 * abnormal by the agent, or had changes near it says so in words; a cell opens beside the run before it.
 */
export function HistoryPage() {
  const { t, lang, note } = useI18n();
  const { routes, runs } = usePatrol();
  const lastRun = (id: string) => Math.max(0, ...runs.filter((x) => x.route === id).map((x) => x.started));
  const withRuns = routes.filter((r) => runs.some((x) => x.route === r.id)).sort((a, b) => lastRun(b.id) - lastRun(a.id)); // latest first
  const [routeId, setRouteId] = useState<string>("");
  const route = withRuns.find((r) => r.id === routeId) ?? withRuns[0];
  const [when, setWhen] = useState<When>("all");
  const [open, setOpen] = useState<{ stopId: string; col: number } | null>(null);

  const columns = useMemo(() => runs
    .filter((r) => r.route === route?.id && r.stops.some((s) => s.photos?.length))
    .filter((r) => when === "all" || (when === "night") === isNight(r.started))
    .sort((a, b) => b.started - a.started)
    .slice(0, COLUMNS), [runs, route?.id, when]);

  const fmt = (s: number) => new Date(s * 1000).toLocaleString(lang, { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });

  if (!route) return <div className={styles.page}><p className={styles.empty}>{t("history.empty")}</p></div>;
  const selected = open && columns[open.col] ? cellOf(columns[open.col]!, open.stopId) : null;
  const before = open ? columns.slice(open.col + 1).map((r) => cellOf(r, open.stopId)).find((c) => c.photo) ?? null : null;
  const stopName = (id: string) => route.stops.find((s) => s.id === id)?.name ?? id;

  return (
    <div className={styles.page}>
      <div className={styles.controls}>
        {withRuns.length > 1 && (
          <select className="field" value={route.id} aria-label={t("history.route")} onChange={(e) => { setRouteId(e.target.value); setOpen(null); }}>
            {withRuns.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          </select>
        )}
        <div className={styles.seg} role="radiogroup" aria-label={t("history.when")}>
          {(["all", "night", "day"] as const).map((w) => (
            <button key={w} role="radio" aria-checked={when === w} className={when === w ? styles.on : ""}
              onClick={() => { setWhen(w); setOpen(null); }}>{t(`history.when.${w}`)}</button>
          ))}
        </div>
        <span className={styles.hint}>{t("history.hint")}</span>
      </div>

      {columns.length === 0 ? <p className={styles.empty}>{t("history.none")}</p> : (
        <div className={styles.scroller}>
          <table className={styles.grid}>
            <thead>
              <tr>
                <th className={styles.stopHead} />
                {columns.map((r) => (
                  <th key={r.id} className={styles.runHead}>
                    <span className="num">{fmt(r.started)}</span>
                    <small>{t(outcomeOf(r) === "completed" ? "history.run.completed" : r.outcome === "aborted" ? "history.run.aborted" : "history.run.incomplete")}</small>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {route.stops.map((s) => (
                <tr key={s.id}>
                  <th className={styles.stopName} scope="row">{s.name}</th>
                  {columns.map((r, col) => {
                    const c = cellOf(r, s.id);
                    const skipped = c.stop?.state === "skipped"; // its photo, if any, is of somewhere else
                    const marks = [
                      skipped && { key: "skipped", text: t(c.stop?.reason?.code === "goal_after_hours" ? "history.closed" : "history.skipped"), cls: styles.markSkip },
                      c.verdict?.abnormal && !skipped && { key: "abnormal", text: t("history.abnormal"), cls: styles.markBad },
                      c.changes > 0 && { key: "changes", text: t("history.changes", { n: c.changes }), cls: styles.markChange },
                    ].filter(Boolean) as { key: string; text: string; cls: string }[];
                    const isOpen = open?.stopId === s.id && open.col === col;
                    return (
                      <td key={r.id}>
                        {c.photo ? (
                          <button className={`${styles.cell} ${isOpen ? styles.cellOpen : ""}`} onClick={() => setOpen(isOpen ? null : { stopId: s.id, col })}
                            aria-label={`${s.name} ${fmt(r.started)}`}>
                            <img src={api.patrolPhoto(r.id, c.photo)} alt="" loading="lazy" />
                            {marks.length > 0 && (
                              <span className={styles.marks}>{marks.map((m) => <span key={m.key} className={`${styles.mark} ${m.cls}`}>{m.text}</span>)}</span>
                            )}
                          </button>
                        ) : skipped ? <span className={styles.noPhoto} title={note(c.stop?.reason)}>{marks[0]!.text}</span>
                          : <span className={styles.noPhoto}>{c.stop ? t("history.noPhoto") : "—"}</span>}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {selected && (
        <section className={styles.viewer} aria-label={stopName(open!.stopId)}>
          <header>
            <b>{stopName(open!.stopId)}</b>
            <button className="btn" onClick={() => setOpen(null)}>{t("map.close")}</button>
          </header>
          <div className={styles.pair}>
            <figure>
              {before?.photo ? <img src={api.patrolPhoto(before.run.id, before.photo)} alt={t("history.before")} /> : <div className={styles.noPhoto}>{t("history.noBefore")}</div>}
              <figcaption>{t("history.before")}{before ? `${t("sep")}${fmt(before.run.started)}` : ""}</figcaption>
            </figure>
            <figure>
              {selected.photo && <img src={api.patrolPhoto(selected.run.id, selected.photo)} alt={t("history.this")} />}
              <figcaption>{t("history.this")}{t("sep")}{fmt(selected.run.started)}</figcaption>
            </figure>
          </div>
          {selected.verdict?.note && selected.stop?.state !== "skipped" && (
            <p className={styles.verdict}>
              <span className={`${styles.mark} ${selected.verdict.abnormal ? styles.markBad : selected.verdict.unclear ? styles.markSkip : styles.markOk}`}>
                {t(selected.verdict.abnormal ? "history.abnormal" : selected.verdict.unclear ? "history.unclear" : "history.normal")}
              </span>
              {selected.verdict.note}
            </p>
          )}
          {selected.stop?.state === "skipped" && <p className={styles.verdict}><span className={`${styles.mark} ${styles.markSkip}`}>{t("history.skipped")}</span>{t("history.skippedWhy")}</p>}
        </section>
      )}
    </div>
  );
}
