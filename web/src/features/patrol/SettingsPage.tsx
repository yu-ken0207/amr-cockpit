import { useEffect, useState } from "react";
import type { PatrolEventType, PatrolSettings, SentrySettings, WorkHours } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { useToast } from "../../ui/Toast";
import { newId } from "./patrolState";
import styles from "./patrol.module.css";

const SEVERITIES = ["low", "medium", "high"] as const;
const REACTIONS = ["notify", "look_closer"] as const;
const BUILTIN = {
  person_down: "patrol.event.person_down", smoke_fire: "patrol.event.smoke_fire", new_object: "patrol.event.new_object",
  gone: "patrol.event.gone", door_open: "patrol.event.door_open", after_hours: "patrol.event.after_hours",
  check_failed: "patrol.event.check_failed",
} as const;

/** What patrols watch for, how the robot reacts, and where the alerts go (docs/patrol-v2.md). */
export function SettingsPage() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const [loaded, setLoaded] = useState<PatrolSettings | null>(null);
  const [events, setEvents] = useState<PatrolEventType[]>([]);
  const [mention, setMention] = useState("");
  const [link, setLink] = useState("");
  const [summary, setSummary] = useState(true);
  const [foreign, setForeign] = useState(true);
  const [offline, setOffline] = useState(true);
  const [webhook, setWebhook] = useState<string | null>(null); // null keeps the stored one, "" removes it
  const [draft, setDraft] = useState({ name: "", look_for: "" });
  const [minCm, setMinCm] = useState(15);
  const [judged, setJudged] = useState(10);
  const [looks, setLooks] = useState(false);
  const [liveCmp, setLiveCmp] = useState(false);
  const [persist, setPersist] = useState(true);
  const [hours, setHours] = useState<WorkHours>({ days: [0, 1, 2, 3, 4], start: "07:00", end: "20:00", holidays: [] });
  const [holiday, setHoliday] = useState("");
  const [sentry, setSentry] = useState<SentrySettings | null>(null);
  const [dirty, setDirty] = useState(false);

  const show = (s: PatrolSettings) => {
    setLoaded(s); setEvents(s.events); setMention(s.discord.mention); setLink(s.discord.link);
    setSummary(s.discord.summary); setForeign(s.discord.foreign); setOffline(s.discord.offline); setWebhook(null); setDirty(false);
    setMinCm(Math.round(s.compare.min_size * 100)); setJudged(s.compare.judged); setLooks(s.compare.looks);
    setLiveCmp(s.compare.live); setPersist(s.compare.persist); setHours(s.hours); setSentry(s.sentry);
  };
  useEffect(() => { void api.patrolSettings().then((s) => s && show(s)); }, []);

  const change = (id: string, upd: Partial<PatrolEventType>) => {
    setEvents((es) => es.map((e) => (e.id === id ? { ...e, ...upd } : e))); setDirty(true);
  };
  const hoursTo = (upd: Partial<WorkHours>) => { setHours((h) => ({ ...h, ...upd })); setDirty(true); };
  const sentryTo = (upd: Partial<SentrySettings>) => { setSentry((v) => v && { ...v, ...upd }); setDirty(true); };
  const within = (v: number, lo: number, hi: number, dflt: number) => (Number.isFinite(v) ? Math.min(hi, Math.max(lo, v)) : dflt);
  const name = (e: PatrolEventType) => (e.builtin && e.id in BUILTIN ? t(BUILTIN[e.id as keyof typeof BUILTIN]) : e.name);
  const save = async () => {
    const compare = { min_size: Math.min(200, Math.max(5, minCm)) / 100, judged: Math.min(50, Math.max(0, judged)), looks, live: liveCmp, persist };
    const sentryOut = sentry && { ...sentry, walk_min: within(Math.round(sentry.walk_min), 1, 120, 15),
      rest_min: within(Math.round(sentry.rest_min), 1, 240, 15), spacing_m: within(sentry.spacing_m, 1, 5, 3) };
    const { saved, detail } = await api.savePatrolSettings({ events, mention, link, summary, foreign, offline, language: lang, webhook, compare, hours, sentry: sentryOut });
    if (saved) { show(saved); toast(t("patrol.set.saved")); } else toast(t("patrol.set.saveFail", { detail }), true);
  };
  const test = async () => {
    const r = await api.testDiscord();
    if (r?.ok) toast(t("patrol.set.testOk")); else toast(t("patrol.set.testFail", { detail: r?.detail ?? "offline" }), true);
  };
  const add = () => {
    if (!draft.name.trim() || !draft.look_for.trim()) return;
    setEvents((es) => [...es, { id: newId("e"), name: draft.name.trim(), look_for: draft.look_for.trim(), live: false,
      severity: "medium", reaction: "notify", discord: true, builtin: false }]);
    setDraft({ name: "", look_for: "" }); setDirty(true);
  };
  if (!loaded) return <div className={styles.settings} />;
  const hookSet = loaded.discord.webhook_set && webhook === null;

  return (
    <div className={styles.settings}>
      <section className={styles.setMain}>
        <table className={styles.events}>
          <thead>
            <tr><th>{t("patrol.set.event")}</th><th>{t("patrol.set.live")}</th><th>{t("patrol.set.severity")}</th>
              <th>{t("patrol.set.reaction")}</th><th>Discord</th><th /></tr>
          </thead>
          <tbody>
            {events.map((e) => (
              <tr key={e.id}>
                <td>
                  <div className={styles.name}>{name(e)}</div>
                  {!e.builtin && <div className={styles.sub}>{e.look_for}</div>}
                  {e.id === "gone" && <div className={styles.sub}>{t("patrol.set.gone")}</div>}
                </td>
                <td>{e.id === "gone" ? <span className={styles.sub}>{t("patrol.set.endOnly")}</span> : (
                  <button className={`${styles.switch} ${e.live ? styles.on : ""}`} aria-pressed={e.live}
                    aria-label={t("patrol.set.live")} onClick={() => change(e.id, { live: !e.live })} />
                )}</td>
                <td><select className="field" value={e.severity}
                  onChange={(ev) => change(e.id, { severity: ev.target.value as PatrolEventType["severity"] })}>
                  {SEVERITIES.map((s) => <option key={s} value={s}>{t(`patrol.ai.sev.${s}`)}</option>)}
                </select></td>
                <td><select className="field" value={e.reaction}
                  onChange={(ev) => change(e.id, { reaction: ev.target.value as PatrolEventType["reaction"] })}>
                  {REACTIONS.map((r) => <option key={r} value={r}>{t(`patrol.set.react.${r}`)}</option>)}
                </select></td>
                <td><button className={`${styles.switch} ${e.discord ? styles.on : ""}`} aria-pressed={e.discord}
                  aria-label="Discord" onClick={() => change(e.id, { discord: !e.discord })} /></td>
                <td>{!e.builtin && <button className={styles.icon} title={t("patrol.set.remove")}
                  onClick={() => { setEvents((es) => es.filter((x) => x.id !== e.id)); setDirty(true); }}>✕</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className={styles.addEvent}>
          <input className="field" placeholder={t("patrol.set.addName")} value={draft.name} maxLength={40}
            onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
          <input className="field" placeholder={t("patrol.set.addLook")} value={draft.look_for} maxLength={200}
            onChange={(e) => setDraft({ ...draft, look_for: e.target.value })} />
          <button className="btn" disabled={!draft.name.trim() || !draft.look_for.trim()} onClick={add}>{t("patrol.set.add")}</button>
        </div>
        <p className={styles.hint}>{t("patrol.set.liveHint")}</p>
      </section>
      <aside className={styles.setSide}>
        <div className={styles.secHead}><span>Discord</span></div>
        <label className={styles.setField}>
          <span>{t("patrol.set.webhook")}</span>
          {hookSet ? (
            <span className={styles.setRow}>
              <span className={styles.main}>{t("patrol.set.webhookSet", { hint: loaded.discord.webhook_hint })}</span>
              <button className="btn" onClick={() => { setWebhook(""); setDirty(true); }}>{t("patrol.set.change")}</button>
            </span>
          ) : (
            <input className="field" type="password" autoComplete="off" placeholder="https://discord.com/api/webhooks/…"
              value={webhook ?? ""} onChange={(e) => { setWebhook(e.target.value); setDirty(true); }} />
          )}
        </label>
        <label className={styles.setField}>
          <span>{t("patrol.set.mention")}</span>
          <input className="field" placeholder={t("patrol.set.mentionHint")} value={mention} maxLength={100}
            onChange={(e) => { setMention(e.target.value); setDirty(true); }} />
        </label>
        <label className={styles.setField}>
          <span>{t("patrol.set.link")}</span>
          <input className="field" placeholder="http://192.0.2.10:8960" value={link} maxLength={200}
            onChange={(e) => { setLink(e.target.value); setDirty(true); }} />
        </label>
        <div className={styles.setRow}>
          <span className={styles.main}>{t("patrol.set.summary")}</span>
          <button className={`${styles.switch} ${summary ? styles.on : ""}`} aria-pressed={summary}
            onClick={() => { setSummary(!summary); setDirty(true); }} />
        </div>
        <div className={styles.setRow}>
          <span className={styles.main}>{t("patrol.set.foreign")}</span>
          <button className={`${styles.switch} ${foreign ? styles.on : ""}`} aria-pressed={foreign}
            onClick={() => { setForeign(!foreign); setDirty(true); }} />
        </div>
        <div className={styles.setRow}>
          <span className={styles.main}>{t("patrol.set.offline")}</span>
          <button className={`${styles.switch} ${offline ? styles.on : ""}`} aria-pressed={offline}
            onClick={() => { setOffline(!offline); setDirty(true); }} />
        </div>
        <p className={styles.hint}>{t("patrol.set.discordHint")}</p>
        <div className={styles.secHead}><span>{t("patrol.set.compare")}</span></div>
        <label className={styles.setField}>
          <span>{t("patrol.set.minSize")}</span>
          <span className={styles.setRow}>
            <input className="field" type="number" min={5} max={200} step={5} value={minCm} style={{ width: 90 }}
              onChange={(e) => { setMinCm(Number(e.target.value)); setDirty(true); }} />
            <span className={styles.main}>{t("patrol.set.cm")}</span>
          </span>
        </label>
        <label className={styles.setField}>
          <span>{t("patrol.set.judged")}</span>
          <input className="field" type="number" min={0} max={50} step={1} value={judged} style={{ width: 90 }}
            onChange={(e) => { setJudged(Number(e.target.value)); setDirty(true); }} />
        </label>
        <div className={styles.setRow}>
          <span className={styles.main}>{t("patrol.set.looks")}</span>
          <button className={`${styles.switch} ${looks ? styles.on : ""}`} aria-pressed={looks} aria-label={t("patrol.set.looks")}
            onClick={() => { setLooks(!looks); setDirty(true); }} />
        </div>
        <div className={styles.setRow}>
          <span className={styles.main}>{t("patrol.set.liveCmp")}</span>
          <button className={`${styles.switch} ${liveCmp ? styles.on : ""}`} aria-pressed={liveCmp} aria-label={t("patrol.set.liveCmp")}
            onClick={() => { setLiveCmp(!liveCmp); setDirty(true); }} />
        </div>
        <div className={styles.setRow}>
          <span className={styles.main}>{t("patrol.set.persist")}</span>
          <button className={`${styles.switch} ${persist ? styles.on : ""}`} aria-pressed={persist} aria-label={t("patrol.set.persist")}
            onClick={() => { setPersist(!persist); setDirty(true); }} />
        </div>
        <p className={styles.hint}>{t("patrol.set.compareHint")} {t("patrol.set.looksHint")} {t("patrol.set.liveCmpHint")} {t("patrol.set.persistHint")}</p>
        <div className={styles.secHead}><span>{t("patrol.set.hours")}</span></div>
        <div className={styles.days}>
          {[0, 1, 2, 3, 4, 5, 6].map((d) => {
            const on = hours.days.includes(d);
            return (
              <button key={d} className={`${styles.day} ${on ? styles.on : ""}`} aria-pressed={on}
                onClick={() => hoursTo({ days: on ? hours.days.filter((x) => x !== d) : [...hours.days, d].sort() })}>
                {t(`day.${d}` as UiKey)}
              </button>
            );
          })}
        </div>
        <div className={styles.setRow}>
          <input type="time" className={styles.picker} value={hours.start} aria-label={t("patrol.set.hoursFrom")}
            onChange={(e) => /^\d\d:\d\d$/.test(e.target.value) && hoursTo({ start: e.target.value })} />
          <span>–</span>
          <input type="time" className={styles.picker} value={hours.end} aria-label={t("patrol.set.hoursTo")}
            onChange={(e) => /^\d\d:\d\d$/.test(e.target.value) && hoursTo({ end: e.target.value })} />
          <span className={styles.main} />
        </div>
        <p className={styles.hint}>{t("patrol.set.hoursHint")}</p>
        <label className={styles.setField}>
          <span>{t("patrol.set.holidays")}</span>
          <span className={styles.setRow}>
            <input type="date" className={styles.picker} value={holiday} aria-label={t("patrol.set.holidays")}
              onChange={(e) => setHoliday(e.target.value)} />
            <button className="btn" disabled={!/^\d{4}-\d{2}-\d{2}$/.test(holiday) || hours.holidays.includes(holiday)}
              onClick={() => { hoursTo({ holidays: [...hours.holidays, holiday].sort() }); setHoliday(""); }}>
              {t("patrol.set.holidayAdd")}
            </button>
          </span>
        </label>
        {hours.holidays.length > 0 && (
          <div className={styles.holidays}>
            {hours.holidays.map((d) => (
              <button key={d} className={styles.holiday} title={t("patrol.set.remove")}
                onClick={() => hoursTo({ holidays: hours.holidays.filter((x) => x !== d) })}>{d} ✕</button>
            ))}
          </div>
        )}
        <p className={styles.hint}>{t("patrol.set.holidaysHint")}</p>
        {sentry && (
          <>
            <div className={styles.secHead}><span>{t("patrol.set.sentry")}</span></div>
            <div className={styles.setRow}>
              <span className={styles.main}>{t("patrol.set.sentryOn")}</span>
              <button className={`${styles.switch} ${sentry.scheduled ? styles.on : ""}`} aria-pressed={sentry.scheduled}
                aria-label={t("patrol.set.sentryOn")} onClick={() => sentryTo({ scheduled: !sentry.scheduled })} />
            </div>
            <div className={styles.setRow}>
              <span>{t("patrol.set.sentryHours")}</span>
              <input type="time" className={styles.picker} value={sentry.start} aria-label={t("patrol.set.hoursFrom")}
                onChange={(e) => /^\d\d:\d\d$/.test(e.target.value) && sentryTo({ start: e.target.value })} />
              <span>–</span>
              <input type="time" className={styles.picker} value={sentry.end} aria-label={t("patrol.set.hoursTo")}
                onChange={(e) => /^\d\d:\d\d$/.test(e.target.value) && sentryTo({ end: e.target.value })} />
              <span className={styles.main} />
            </div>
            <div className={styles.setRow}>
              <span>{t("patrol.set.sentryWalk")}</span>
              <input className="field" type="number" min={1} max={120} step={1} value={sentry.walk_min} style={{ width: 64 }}
                onChange={(e) => sentryTo({ walk_min: Number(e.target.value) })} />
              <span>{t("patrol.set.minutes")}</span>
              <span>{t("patrol.set.sentryRest")}</span>
              <input className="field" type="number" min={1} max={240} step={1} value={sentry.rest_min} style={{ width: 64 }}
                onChange={(e) => sentryTo({ rest_min: Number(e.target.value) })} />
              <span className={styles.main}>{t("patrol.set.minutes")}</span>
            </div>
            <div className={styles.setRow}>
              <span>{t("patrol.set.sentrySpacing")}</span>
              <input className="field" type="number" min={1} max={5} step={0.5} value={sentry.spacing_m} style={{ width: 64 }}
                onChange={(e) => sentryTo({ spacing_m: Number(e.target.value) })} />
              <span className={styles.main}>{t("patrol.set.metres")}</span>
            </div>
            <div className={styles.setRow}>
              <span>{t("patrol.set.sentryWall")}</span>
              <input className="field" type="number" min={0.2} max={1} step={0.05} value={sentry.wall_m} style={{ width: 64 }}
                onChange={(e) => sentryTo({ wall_m: Number(e.target.value) })} />
              <span className={styles.main}>{t("patrol.set.metres")}</span>
            </div>
            <div className={styles.setRow}>
              <span className={styles.main}>{t("patrol.set.sentrySpeak")}</span>
              <button className={`${styles.switch} ${sentry.speak ? styles.on : ""}`} aria-pressed={sentry.speak}
                aria-label={t("patrol.set.sentrySpeak")} onClick={() => sentryTo({ speak: !sentry.speak })} />
            </div>
            <label className={styles.setField}>
              <span>{t("patrol.set.sentrySay")}</span>
              <input className="field" maxLength={200} placeholder={t("patrol.set.sentrySayDefault")} value={sentry.say}
                disabled={!sentry.speak} onChange={(e) => sentryTo({ say: e.target.value })} />
            </label>
            <div className={styles.setRow}>
              <span className={styles.main}>{t("patrol.set.sentryMask")}</span>
              <button className={`${styles.switch} ${sentry.mask_sent ? styles.on : ""}`} aria-pressed={sentry.mask_sent}
                aria-label={t("patrol.set.sentryMask")} onClick={() => sentryTo({ mask_sent: !sentry.mask_sent })} />
            </div>
            <p className={styles.hint}>{t("patrol.set.sentryHint")}</p>
          </>
        )}
        <div className={styles.setRow}>
          <button className="btn" disabled={dirty || !loaded.discord.webhook_set} onClick={test}>{t("patrol.set.test")}</button>
          <span className={styles.main} />
          <button className="btn primary" disabled={!dirty} onClick={save}>{t("patrol.set.save")}</button>
        </div>
      </aside>
    </div>
  );
}
