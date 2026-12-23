import { useEffect, useState } from "react";
import type { CapturePlan, FindRequest, FindRun, PatrolRoute } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useLink, useRobot, useStatic } from "../../state/robot";
import { Panel } from "../../ui/Panel";
import { useToast } from "../../ui/Toast";
import banner from "../patrol/patrol.module.css";
import styles from "./follow.module.css";

/** Look for something or someone: what, where (a capture plan's turns or a patrol route's stops), and what was found. */
export function FindPanel() {
  const { t, lang } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { state, canAct } = useRobot();
  const [what, setWhat] = useState("");
  const [kind, setKind] = useState<"thing" | "person">("thing");
  const [where, setWhere] = useState(""); // "plan:<id>" or "route:<id>"
  const [firstOnly, setFirstOnly] = useState(true);
  const [stay, setStay] = useState(true);
  const [headings, setHeadings] = useState(8);
  const [plans, setPlans] = useState<CapturePlan[]>([]);
  const [routes, setRoutes] = useState<PatrolRoute[]>([]);
  const [runs, setRuns] = useState<FindRun[]>([]);
  const live = state?.find ?? null;
  useEffect(() => {
    void api.captureInfo().then((c) => c && setPlans(c.plans));
    void api.patrolRoutes().then((r) => r && setRoutes(r));
  }, []);
  useEffect(() => { void api.findRuns().then((r) => r && setRuns(r)); }, [live?.run, live?.found.length]);
  useEffect(() => { if (!where && plans[0]) setWhere(`plan:${plans[0].id}`); }, [plans, where]);

  const start = () => {
    const [src, id] = where.split(":");
    const req: FindRequest = {
      what: what.trim(), kind, question: t("find.question", { what: what.trim() }),
      source: src === "route" ? "route" : "plan", plan: src === "plan" ? id! : null, route: src === "route" ? id! : null,
      area: null, places: [], first_only: firstOnly, stay, headings, lang,
    };
    if (!link.act({ t: "find_start", request: req })) toast(t("toast.someoneElse"), true);
  };
  const last = runs[0];
  const sw = (on: boolean, set: (v: boolean) => void, label: string, hint: string) => (
    <div className={styles.row}>
      <div className={styles.main}><div className={styles.name}>{label}</div><div className={styles.sub}>{hint}</div></div>
      <button className={`${styles.switch} ${on ? styles.on : ""}`} role="switch" aria-checked={on} aria-label={label}
        onClick={() => set(!on)} />
    </div>
  );
  return (
    <Panel title={t("find.title")}>
      <div className={styles.scroll}>
        <div className={styles.card}>
          <div className={styles.row}>
            <input className="field" style={{ flex: 1 }} value={what} maxLength={100} placeholder={t("find.what")}
              aria-label={t("find.what")} onChange={(e) => setWhat(e.target.value)} />
          </div>
          <div className={styles.row}>
            <div className={styles.main}><div className={styles.name}>{t("find.kind")}</div></div>
            {(["thing", "person"] as const).map((k) => (
              <button key={k} className={`btn ${kind === k ? "primary" : ""}`} style={{ height: 30 }} onClick={() => setKind(k)}>
                {t(`find.kind.${k}`)}
              </button>
            ))}
          </div>
          <div className={styles.row}>
            <div className={styles.main}><div className={styles.name}>{t("find.where")}</div></div>
            <select className="field" style={{ maxWidth: 170 }} value={where} onChange={(e) => setWhere(e.target.value)}>
              {plans.length > 0 && <optgroup label={t("find.plans")}>{plans.map((p) => <option key={p.id} value={`plan:${p.id}`}>{p.name}</option>)}</optgroup>}
              {routes.length > 0 && <optgroup label={t("find.routes")}>{routes.map((r) => <option key={r.id} value={`route:${r.id}`}>{r.name}</option>)}</optgroup>}
            </select>
          </div>
          {sw(firstOnly, setFirstOnly, t("find.firstOnly"), t("find.firstOnly.hint"))}
          {sw(stay, setStay, t("find.stay"), t("find.stay.hint"))}
          <div className={styles.row}>
            <div className={styles.main}><div className={styles.name}>{t("find.headings")}</div><div className={styles.sub}>{t("find.headings.hint")}</div></div>
            <input className="field" type="number" style={{ width: 64 }} min={4} max={12} value={headings}
              onChange={(e) => setHeadings(Math.min(12, Math.max(4, Number(e.target.value) || 8)))} />
          </div>
        </div>
        <div className={styles.status} role="status">
          <div className={styles.phase}>
            <span className={`${styles.dot ?? ""} ${live ? styles.go ?? "" : ""}`} />
            {live ? t(`find.phase.${live.phase}`, { i: live.place + 1, n: live.places }) : t("find.idle")}
          </div>
          {live && <div className={styles.line}>{t("find.found", { n: live.found.length })}</div>}
          {!live && <div className={styles.hint}>{t("find.howTo")}</div>}
        </div>
        <div className={styles.acts}>
          {live ? (
            <button className={`btn ${styles.danger}`} onClick={() => link.send({ t: "find_stop" })}>{t("find.stop")}</button>
          ) : (
            <button className="btn primary" disabled={!canAct || !what.trim() || !where} onClick={start}>{t("find.start")}</button>
          )}
        </div>
        {last && <FindResult run={last} title={t("find.last", { what: last.request.what, outcome: t(`find.outcome.${last.outcome}`) })} />}
      </div>
    </Panel>
  );
}

/** What a look round came to: the pictures it was found in, or that it was not. */
export function FindResult({ run, title }: { run: FindRun; title: string }) {
  const { t } = useI18n();
  const { locations } = useStatic();
  const near = (x: number, y: number) => { // said by the nearest saved place
    const best = locations.map((l) => ({ l, d: Math.hypot(l.x - x, l.y - y) })).sort((a, b) => a.d - b.d)[0];
    return best ? t("find.at", { name: best.l.id === "home" ? t("label.charger") : best.l.name, d: best.d.toFixed(1) }) : t("find.atUnknown");
  };
  return (
    <>
      <div className={styles.secHead}>{title}</div>
      <div className={styles.card}>
        {run.found.length === 0 && <div className={styles.row}><div className={styles.sub}>{t("find.none")}</div></div>}
        {run.found.map((h) => (
          <div key={h.photo} className={styles.row}>
            <a href={api.findPhoto(run.id, h.photo)} target="_blank" rel="noreferrer">
              <img src={api.findPhoto(run.id, h.photo)} alt={h.by === "detector" ? t("find.byDetector") : h.note} style={{ width: 96, borderRadius: 8 }} loading="lazy" />
            </a>
            <div className={styles.main}>
              <div className={styles.name}>{h.by === "detector" ? t("find.byDetector") : h.note}</div>
              <div className={styles.sub}>
                {h.x != null && h.y != null ? near(h.x, h.y) : t("find.atUnknown")}
              </div>
            </div>
          </div>
        ))}
      </div>
    </>
  );
}

/** While it looks: where it is in the search and a way to stop. */
export function FindBanner() {
  const { t } = useI18n();
  const link = useLink();
  const { state } = useRobot();
  const live = state?.find;
  if (!live) return null;
  return (
    <div className={`glass ${banner.banner}`} role="status">
      <div className={banner.bannerHead}><span className={`${styles.dot ?? ""} ${styles.go ?? ""}`} />{t("find.banner", { what: live.what })}</div>
      <div className={banner.nowLine}>
        {t(`find.phase.${live.phase}`, { i: live.place + 1, n: live.places })}
        <em> · {t("find.found", { n: live.found.length })}</em>
      </div>
      <div className={banner.acts}>
        <button className={`btn ${styles.danger}`} onClick={() => link.send({ t: "find_stop" })}>{t("find.stop")}</button>
      </div>
    </div>
  );
}
