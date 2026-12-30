import { useEffect, useState } from "react";
import type { Incident, IncidentClose, IncidentStep, PatrolRun } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { useLayout } from "../../ui/useLayout";
import { BeforeAfter } from "../patrol/BeforeAfter";
import { pairOfTarget } from "../patrol/compare";
import s from "./incidents.module.css";

type Outcome = IncidentClose["outcome"];
const OUTCOMES: Outcome[] = ["real", "false_alarm", "fixed_thing"];

/** Alerts somebody has to see to (docs/incidents.md): the open ones first, then the closed. One is taken ("I'm on it")
 *  and closed with what it was; while the sentry guards it, or a task waits for it, closing also sends the robot on or home. */
export function IncidentsModal({ focus, onClose }: { focus: string | null; onClose: () => void }) {
  const { t } = useI18n();
  const { state } = useRobot();
  const { compact } = useLayout();
  const [list, setList] = useState<Incident[] | null>(null);
  const [picked, setPicked] = useState<string | null>(focus);
  const rev = state?.incidents?.rev ?? 0;

  useEffect(() => {
    let live = true;
    void api.incidents().then((l) => {
      if (!live || !l) return;
      setList(l);
      setPicked((p) => p ?? (compact ? null : (l.find((i) => i.state !== "closed") ?? l[0])?.id ?? null));
    });
    return () => { live = false; };
  }, [rev, compact]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !(e.target as HTMLElement).closest("input, select, textarea")) onClose();
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose]);

  const one = list?.find((i) => i.id === picked) ?? null;
  const open = (list ?? []).filter((i) => i.state !== "closed");
  const closed = (list ?? []).filter((i) => i.state === "closed");
  const changed = (inc: Incident) => setList((l) => l?.map((i) => (i.id === inc.id ? inc : i)) ?? l);

  const rows = (
    <div className={s.list}>
      {list && list.length === 0 && <p className={s.empty}>{t("incident.none")}</p>}
      {open.length > 0 && <h3 className={s.group}>{t("incident.open")}</h3>}
      {open.map((i) => <Row key={i.id} inc={i} on={i.id === picked} pick={() => setPicked(i.id)} />)}
      {closed.length > 0 && <h3 className={s.group}>{t("incident.closed")}</h3>}
      {closed.map((i) => <Row key={i.id} inc={i} on={i.id === picked} pick={() => setPicked(i.id)} />)}
    </div>
  );
  return (
    <div className={s.modal} onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`glass ${s.panel}`} role="dialog" aria-label={t("incident.title")}>
        <header className={s.head}>
          {compact && one ? <button className={s.back} onClick={() => setPicked(null)}>‹ {t("incident.title")}</button>
            : <h2>{t("incident.title")}</h2>}
          <div className={s.spacer} />
          <button className="btn" onClick={onClose}>{t("map.close")}</button>
        </header>
        {compact ? (one ? <Detail key={one.id} inc={one} changed={changed} /> : rows)
          : <div className={s.body}>{rows}{one ? <Detail key={one.id} inc={one} changed={changed} /> : <div />}</div>}
      </div>
    </div>
  );
}

function when(at: number, lang: string): string {
  const d = new Date(at * 1000);
  const today = new Date().toDateString() === d.toDateString();
  return d.toLocaleString(lang, today ? { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }
    : { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
}

function Chip({ inc }: { inc: Incident }) {
  const { t } = useI18n();
  if (inc.state === "open") return <span className={`${s.chip} ${s.waiting}`}>{t("incident.waiting")}</span>;
  if (inc.state === "taken") return <span className={`${s.chip} ${s.taken}`}>{t("incident.takenBy", { who: inc.taken_by || t("incident.someone") })}</span>;
  return <span className={`${s.chip} ${inc.outcome === "real" ? s.real : s.done}`}>{t(`incident.outcome.${inc.outcome ?? "real"}` as UiKey)}</span>;
}

function Row({ inc, on, pick }: { inc: Incident; on: boolean; pick: () => void }) {
  const { lang } = useI18n();
  return (
    <button className={`${s.row} ${on ? s.on : ""}`} onClick={pick} aria-current={on}>
      <span className={s.rowTop}><b className="num">{when(inc.at, lang)}</b><span className={s.rowTitle}>{inc.title}</span></span>
      <span className={s.rowBottom}><Chip inc={inc} /><span className={`dim ${s.where}`}>{inc.where}</span></span>
    </button>
  );
}

function Detail({ inc, changed }: { inc: Incident; changed: (inc: Incident) => void }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const { state, mayRun } = useRobot();
  const [closing, setClosing] = useState(false);
  const [outcome, setOutcome] = useState<Outcome>("real");
  const [note, setNote] = useState("");
  const sentry = state?.sentry;
  const live = state?.assistant;
  const onHold = inc.source === "assistant" && live?.task === inc.ref && live.hold?.target === inc.target;
  const guards = onHold || inc.source === "sentry" && sentry?.phase === "guarding" && sentry.session === inc.ref && sentry.event?.id === inc.target;
  const [then, setThen] = useState<"continue" | "home" | "">(guards && mayRun ? "continue" : "");
  const [busy, setBusy] = useState(false);
  const [run, setRun] = useState<PatrolRun | null>(null); // a patrol's: its photos beside the earlier round's
  useEffect(() => { if (inc.source === "patrol") void api.patrolRun(inc.ref).then(setRun); }, [inc.source, inc.ref]);
  const pair = run && pairOfTarget(run, inc.target, (c) => t(`patrol.change.${c.kind}`), (name) => t("patrol.compare.gone", { name }));
  const goOn = inc.source === "assistant" ? "hold.continue" : "sentry.continue";

  const take = async () => {
    setBusy(true);
    const r = await api.incidentTake(inc.id);
    setBusy(false);
    if (r.saved) changed(r.saved); else toast(t("incident.failed"), true);
  };
  const close = async () => {
    setBusy(true);
    const r = await api.incidentClose(inc.id, { outcome, note, then: guards && mayRun && then ? then : null });
    setBusy(false);
    if (r.saved) { changed(r.saved); setClosing(false); } else toast(t("incident.failed"), true);
  };
  const step = (st: IncidentStep) => {
    const who = st.by || t("incident.someone");
    const text = st.what === "closed" ? t("incident.step.closed", { who, outcome: t(`incident.outcome.${st.note || "real"}` as UiKey) })
      : st.what === "robot" ? t("incident.step.robot", { who, what: t(st.note === "home" ? "sentry.home" : goOn) })
        : st.what === "escalated" ? t("incident.step.escalated")
          : t(`incident.step.${st.what}` as UiKey, { who });
    return <li key={`${st.at}-${st.what}`}><span className="num dim">{when(st.at, lang)}</span>{text}</li>;
  };

  return (
    <div className={s.detail}>
      <div className={s.title}>
        <h3>{inc.title}</h3>
        <Chip inc={inc} />
      </div>
      <p className="dim">{[when(inc.at, lang), inc.where].filter(Boolean).join(t("sep"))}</p>
      {pair ? <BeforeAfter pair={pair} /> : inc.photo && <img className={s.photo} src={inc.photo.replace(/^\//, "")} alt={inc.title} />}
      {inc.state === "closed" && inc.note && <p className={s.note}>{inc.note}</p>}
      <ul className={s.steps}>
        <li><span className="num dim">{when(inc.at, lang)}</span>{t("incident.step.told")}</li>
        {inc.steps.map(step)}
      </ul>
      {inc.state !== "closed" && !closing && (
        <div className={s.actions}>
          {inc.state === "open" && <button className="btn primary" disabled={busy} onClick={() => void take()}>{t("incident.take")}</button>}
          <button className={`btn ${inc.state === "taken" ? "primary" : ""}`} disabled={busy} onClick={() => setClosing(true)}>{t("incident.close")}</button>
        </div>
      )}
      {closing && (
        <div className={s.form}>
          <div className={s.seg} role="radiogroup" aria-label={t("incident.close")}>
            {OUTCOMES.map((o) => (
              <button key={o} role="radio" aria-checked={outcome === o} className={outcome === o ? s.segOn : ""}
                onClick={() => setOutcome(o)}>{t(`incident.outcome.${o}` as UiKey)}</button>
            ))}
          </div>
          <p className="dim">{t(`incident.hint.${outcome}` as UiKey)}</p>
          {outcome === "real" && (
            <textarea className={`field ${s.text}`} maxLength={300} rows={2} placeholder={t("incident.note")} aria-label={t("incident.note")}
              value={note} onChange={(e) => setNote(e.target.value)} />
          )}
          {guards && mayRun && (
            <label className={s.then}>
              <span>{t("incident.then")}</span>
              <select className="field" value={then} onChange={(e) => setThen(e.target.value as typeof then)}>
                <option value="continue">{t(goOn)}</option>
                <option value="home">{t("sentry.home")}</option>
                <option value="">{t("incident.then.stay")}</option>
              </select>
            </label>
          )}
          <div className={s.actions}>
            <button className="btn primary" disabled={busy} onClick={() => void close()}>{t("incident.close")}</button>
            <button className="btn" disabled={busy} onClick={() => setClosing(false)}>{t("incident.cancel")}</button>
          </div>
        </div>
      )}
    </div>
  );
}
