import { useEffect, useMemo, useState } from "react";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { useRobot } from "../../state/robot";
import { usePatrol } from "../patrol/patrolState";
import { PeriodReport } from "../reports/Reports";
import styles from "./records.module.css";
import { GROUPS, timeline, type Entry, type Group, type Kept } from "./timeline";

const DAYS = [7, 30, 0] as const; // 0: all that is kept
const RELOAD_MS = 30_000;
const STEP = 100; // rows drawn at a time

/** Everything that happened in one list by day: incidents, patrols, the sentry and the guard, photos, drives, finds,
 *  deliveries and captures. A row opens the record itself. */
export function RecordsPage({ open }: { open: (e: Entry) => void }) {
  const { t, lang } = useI18n();
  const { state } = useRobot();
  const { runs, markSeen } = usePatrol();
  const [kept, setKept] = useState<Omit<Kept, "runs"> | null>(null);
  const [group, setGroup] = useState<Group | "all">("all");
  const [days, setDays] = useState<number>(DAYS[0]);
  const [rows, setRows] = useState(STEP);
  const [report, setReport] = useState(false);
  useEffect(markSeen, [markSeen]); // looking at the records clears the dot on the button

  const key = [state?.incidents?.rev, state?.sentry?.session, state?.guard?.session, state?.drive?.id, state?.records_rev].join("|");
  useEffect(() => {
    let live = true;
    const load = async () => {
      const [incidents, sentries, guards, photos, drives, finds, deliveries, capture] = await Promise.all([api.incidents(), api.sentrySessions(),
        api.guardSessions(), api.photos(), api.drives(), api.findRuns(), api.deliveryRuns(), api.captureInfo()]);
      if (live) setKept({ incidents, sentries, guards, photos: photos?.photos ?? null, drives: drives?.drives ?? null, finds, deliveries, captures: capture?.runs ?? null });
    };
    void load();
    const id = setInterval(() => void load(), RELOAD_MS);
    return () => { live = false; clearInterval(id); };
  }, [key]);

  const all = useMemo(() => {
    if (!kept) return null;
    const from = new Date();
    from.setHours(0, 0, 0, 0);
    from.setDate(from.getDate() - days + 1);
    return timeline({ ...kept, runs }, t, days ? +from / 1000 : 0);
  }, [kept, runs, days, t]);
  const shown = all?.filter((e) => group === "all" || e.group === group) ?? [];
  const waiting = all?.filter((e) => e.group === "incident" && e.look).length ?? 0;
  const byDay: { day: string; entries: Entry[] }[] = [];
  for (const e of shown.slice(0, rows)) {
    const day = new Date(e.at * 1000).toLocaleDateString(lang, { month: "long", day: "numeric", weekday: "short" });
    if (byDay.at(-1)?.day === day) byDay.at(-1)!.entries.push(e); else byDay.push({ day, entries: [e] });
  }
  const hhmm = (at: number) => new Date(at * 1000).toTimeString().slice(0, 5);

  return (
    <div className={styles.page}>
      <div className={styles.bar}>
        <div className={styles.filters} role="group" aria-label={t("records.filter")}>
          {(["all", ...GROUPS] as const).map((g) => (
            <button key={g} className={`chip glass ${group === g ? "on" : ""}`} aria-pressed={group === g}
              onClick={() => { setGroup(g); setRows(STEP); }}>
              {t(`records.group.${g}` as UiKey)}{g === "incident" && waiting > 0 && <span className={styles.count}>{waiting}</span>}
            </button>
          ))}
        </div>
        <select className="field" aria-label={t("records.span")} value={days} onChange={(e) => { setDays(Number(e.target.value)); setRows(STEP); }}>
          {DAYS.map((d) => <option key={d} value={d}>{d ? t("records.days", { n: d }) : t("records.allDays")}</option>)}
        </select>
        <button className="btn" aria-expanded={report} onClick={() => setReport(!report)}>{t("report.period")}</button>
      </div>
      {report && <PeriodReport onClose={() => setReport(false)} />}
      <div className={`glass ${styles.list}`}>
        {all && !shown.length && <p className={styles.empty}>{t("records.none")}</p>}
        {byDay.map((d) => (
          <section key={d.day}>
            <h2>{d.day}</h2>
            {d.entries.map((e) => (
              <button key={`${e.tag}${e.id}`} className={styles.row} onClick={() => open(e)}>
                <b className="num">{hhmm(e.at)}</b>
                <span className={styles.thumb}>{e.photo && <img src={e.photo} alt="" loading="lazy" />}</span>
                <span className={styles.text}><b>{e.title}</b>{e.note && <span>{e.note}</span>}</span>
                {e.look && <span className={styles.look}>{t(e.group === "incident" ? "records.open" : "records.look")}</span>}
                <span className={styles.tag}>{t(e.tag)}</span>
                <i aria-hidden>›</i>
              </button>
            ))}
          </section>
        ))}
        {shown.length > rows && <button className={`btn ${styles.more}`} onClick={() => setRows(rows + STEP)}>{t("records.more")}</button>}
      </div>
    </div>
  );
}
