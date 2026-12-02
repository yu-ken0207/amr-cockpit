import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import type { GuardSettings, PatrolEventType, PatrolSettings, SentrySettings, WorkHours } from "../../api/protocol";
import { api } from "../../api/rest";
import { LANGS, useI18n, type Lang, type UiKey } from "../../i18n";
import { useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { useLayout } from "../../ui/useLayout";
import { setTransport, useTransport, type Transport } from "../cameras/transport";
import { newId } from "../patrol/patrolState";
import { SECTIONS, toUpdate, within, type Section } from "./settings";
import p from "../patrol/patrol.module.css";
import s from "./settings.module.css";

const SEVERITIES = ["low", "medium", "high"] as const;
const REACTIONS = ["notify", "look_closer"] as const;
const BUILTIN = {
  person_down: "patrol.event.person_down", smoke_fire: "patrol.event.smoke_fire", new_object: "patrol.event.new_object",
  gone: "patrol.event.gone", door_open: "patrol.event.door_open", after_hours: "patrol.event.after_hours",
  check_failed: "patrol.event.check_failed",
} as const;
const TIME = /^\d\d:\d\d$/;

/** The stored settings and a way to change them: every change is saved at once (one at a time, in order). */
function useSettings() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const [doc, setDoc] = useState<PatrolSettings | null>(null);
  const latest = useRef<PatrolSettings | null>(null);
  const queue = useRef<Promise<void>>(Promise.resolve());
  useEffect(() => { void api.patrolSettings().then((d) => { if (d) { latest.current = d; setDoc(d); } }); }, []);

  // undo: puts back what this change took away, into the settings as they are by then
  const save = useCallback((next: PatrolSettings, opts: { webhook?: string | null; said?: string;
    undo?: (now: PatrolSettings) => PatrolSettings } = {}) => {
    latest.current = next;
    setDoc(next);
    queue.current = queue.current.then(async () => {
      const { saved, detail } = await api.savePatrolSettings(toUpdate(next, lang, opts.webhook ?? null));
      if (!saved) {
        toast(t("patrol.set.saveFail", { detail }), true);
        const back = await api.patrolSettings();
        if (back) { latest.current = back; setDoc(back); }
        return;
      }
      if (latest.current === next) { latest.current = saved; setDoc(saved); }
      const undo = opts.undo;
      toast(opts.said ?? t("patrol.set.saved"), false, undo && {
        label: t("toast.undo"), run: () => { if (latest.current) save(undo(latest.current)); },
      });
    });
  }, [lang, t, toast]);
  return { doc, save };
}

/** Settings, the way iOS has them: a list of sections, each its own page; changes are saved as they are made. */
export function SettingsModal({ onClose, start, signedIn }: { onClose: () => void; start?: Section; signedIn: boolean }) {
  const { t } = useI18n();
  const { compact } = useLayout();
  const [section, setSection] = useState<Section | null>(start ?? (compact ? null : "notify"));
  const { doc, save } = useSettings();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !(e.target as HTMLElement).closest("input, select, textarea")) onClose();
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose]);

  const nav = (
    <nav className={s.nav} aria-label={t("settings.title")}>
      {SECTIONS.map((k) => (
        <button key={k} className={`${s.navRow} ${section === k && !compact ? s.on : ""}`} aria-current={section === k}
          onClick={() => setSection(k)}>
          <span>{t(`settings.${k}` as UiKey)}</span>{compact && <span className={s.chevron}>›</span>}
        </button>
      ))}
      {signedIn && (
        <button className={`${s.navRow} ${s.signOut}`} onClick={() => { void api.logout().then(() => location.reload()); }}>
          {t("logout")}
        </button>
      )}
    </nav>
  );
  const page = section && (
    <div className={s.page}>
      <h3 className={s.pageTitle}>{t(`settings.${section}` as UiKey)}</h3>
      {section === "display" ? <Display /> : !doc ? null
        : section === "notify" ? <Notify doc={doc} save={save} />
          : section === "hours" ? <Hours doc={doc} save={save} />
            : section === "sentry" ? <Sentry doc={doc} save={save} />
            : section === "guard" ? <Guard doc={doc} save={save} />
              : section === "events" ? <Events doc={doc} save={save} compact={compact} goNotify={() => setSection("notify")} />
                : <Compare doc={doc} save={save} />}
    </div>
  );

  return (
    <div className={s.modal} onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className={`glass ${s.panel}`} role="dialog" aria-label={t("settings.title")}>
        <header className={s.head}>
          {compact && section ? (
            <button className={s.back} onClick={() => setSection(null)}>‹ {t("settings.title")}</button>
          ) : <h2>{t("settings.title")}</h2>}
          <div className={s.spacer} />
          <button className="btn" onClick={onClose}>{t("map.close")}</button>
        </header>
        {compact ? (section ? page : nav) : <div className={s.body}>{nav}{page}</div>}
      </div>
    </div>
  );
}

type Save = ReturnType<typeof useSettings>["save"];
interface PageProps { doc: PatrolSettings; save: Save }

function Card({ children }: { children: ReactNode }) {
  return <div className={s.card}>{children}</div>;
}

/** One line of a card: what it is (and a word on it), then its control. */
function Item({ label, hint, children, stack, onLabel }: { label: string; hint?: string; children?: ReactNode; stack?: boolean;
  onLabel?: () => void }) {
  return (
    <div className={`${s.item} ${stack ? s.stack : ""}`}>
      <div className={`${s.label} ${onLabel ? s.pressable : ""}`} onClick={onLabel}>
        <div>{label}</div>{hint && <div className={s.hint}>{hint}</div>}
      </div>
      {children}
    </div>
  );
}

function Switch({ on, label, onChange, disabled }: { on: boolean; label: string; onChange: (on: boolean) => void; disabled?: boolean }) {
  return <button className={`${p.switch} ${on ? p.on : ""}`} aria-pressed={on} aria-label={label} disabled={disabled}
    onClick={() => onChange(!on)} />;
}

/** A line with a switch: the words switch it too, as on a phone. */
function Toggle({ label, hint, on, onChange }: { label: string; hint?: string; on: boolean; onChange: (on: boolean) => void }) {
  return (
    <Item label={label} hint={hint} onLabel={() => onChange(!on)}>
      <Switch on={on} label={label} onChange={onChange} />
    </Item>
  );
}

/** A text box saved when it is left (or on Enter), not on every key. */
function TextField({ value, onSave, ...rest }: { value: string; onSave: (v: string) => void; placeholder?: string;
  maxLength?: number; disabled?: boolean; label: string }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  const done = () => { if (text !== value) onSave(text); };
  return <input className={`field ${s.text}`} value={text} aria-label={rest.label} placeholder={rest.placeholder}
    maxLength={rest.maxLength} disabled={rest.disabled} onChange={(e) => setText(e.target.value)} onBlur={done}
    onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />;
}

/** A number saved when it is left, kept within lo..hi on that step; anything else puts the stored one back. */
function NumberField({ value, onSave, lo, hi, step, unit, label }: { value: number; onSave: (v: number) => void; lo: number;
  hi: number; step: number; unit?: string; label: string }) {
  const [text, setText] = useState(String(value));
  useEffect(() => setText(String(value)), [value]);
  const done = () => {
    const v = within(text, lo, hi, step);
    if (v == null || v === value) { setText(String(value)); return; }
    setText(String(v)); onSave(v);
  };
  return (
    <span className={s.number}>
      <input className="field" type="number" inputMode="decimal" min={lo} max={hi} step={step} value={text} aria-label={label}
        onChange={(e) => setText(e.target.value)} onBlur={done}
        onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />
      {unit && <span className={s.unit}>{unit}</span>}
    </span>
  );
}

function Notify({ doc, save }: PageProps) {
  const { t } = useI18n();
  const toast = useToast();
  const d = doc.discord;
  const [changing, setChanging] = useState(!d.webhook_set);
  const [hook, setHook] = useState("");
  const [removing, setRemoving] = useState(false);
  useEffect(() => { setChanging(!d.webhook_set); setRemoving(false); }, [d.webhook_set, d.webhook_hint]);
  const discord = (upd: Partial<PatrolSettings["discord"]>) => save({ ...doc, discord: { ...d, ...upd } });
  const sendHook = () => {
    if (!hook.trim()) { if (d.webhook_set) setChanging(false); return; }
    save(doc, { webhook: hook.trim() });
    setHook("");
  };
  const test = async () => {
    const r = await api.testDiscord();
    if (r?.ok) toast(t("patrol.set.testOk")); else toast(t("patrol.set.testFail", { detail: r?.detail ?? "offline" }), true);
  };
  return (
    <>
      <Card>
        <Item label={t("patrol.set.webhook")} hint={t("patrol.set.webhookHint")} stack>
          {changing ? (
            <span className={s.inline}>
              <input className={`field ${s.text}`} type="password" autoComplete="off" placeholder="https://discord.com/api/webhooks/…"
                aria-label={t("patrol.set.webhook")} value={hook} onChange={(e) => setHook(e.target.value)} onBlur={sendHook}
                onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />
            </span>
          ) : (
            <span className={s.inline}>
              <span className={s.value}>{t("patrol.set.webhookSet", { hint: d.webhook_hint })}</span>
              <button className="btn" onClick={() => setChanging(true)}>{t("patrol.set.change")}</button>
              <button className={`btn ${removing ? "danger" : ""}`}
                onClick={() => { if (removing) save(doc, { webhook: "", said: t("patrol.set.webhookRemoved") }); else setRemoving(true); }}
                onBlur={() => setRemoving(false)}>
                {t(removing ? "patrol.set.removeSure" : "patrol.set.removeHook")}
              </button>
            </span>
          )}
        </Item>
        <Item label={t("patrol.set.mention")}>
          <TextField label={t("patrol.set.mention")} placeholder={t("patrol.set.mentionHint")} value={d.mention} maxLength={100}
            onSave={(v) => discord({ mention: v })} />
        </Item>
        <Item label={t("patrol.set.link")}>
          <TextField label={t("patrol.set.link")} placeholder="http://192.0.2.10:8960" value={d.link} maxLength={200}
            onSave={(v) => discord({ link: v })} />
        </Item>
      </Card>
      <Card>
        <Toggle label={t("patrol.set.summary")} on={d.summary} onChange={(v) => discord({ summary: v })} />
        <Toggle label={t("patrol.set.foreign")} on={d.foreign} onChange={(v) => discord({ foreign: v })} />
        <Toggle label={t("patrol.set.offline")} on={d.offline} onChange={(v) => discord({ offline: v })} />
      </Card>
      <p className={s.foot}>{t("patrol.set.discordHint")}</p>
      <div><button className="btn" disabled={!d.webhook_set} onClick={() => void test()}>{t("patrol.set.test")}</button></div>
    </>
  );
}

function Hours({ doc, save }: PageProps) {
  const { t } = useI18n();
  const [holiday, setHoliday] = useState("");
  const hours = doc.hours;
  const to = (upd: Partial<WorkHours>) => save({ ...doc, hours: { ...hours, ...upd } });
  const drop = (day: string) => save({ ...doc, hours: { ...hours, holidays: hours.holidays.filter((x) => x !== day) } }, {
    said: t("patrol.set.holidayRemoved", { day }),
    undo: (now) => ({ ...now, hours: { ...now.hours, holidays: [...new Set([...now.hours.holidays, day])].sort() } }),
  });
  return (
    <>
      <Card>
        <Item label={t("patrol.set.hours")} hint={t("patrol.set.hoursHint")} stack>
          <div className={p.days}>
            {[0, 1, 2, 3, 4, 5, 6].map((d) => {
              const on = hours.days.includes(d);
              return (
                <button key={d} className={`${p.day} ${on ? p.on : ""}`} aria-pressed={on}
                  onClick={() => to({ days: on ? hours.days.filter((x) => x !== d) : [...hours.days, d].sort() })}>
                  {t(`day.${d}` as UiKey)}
                </button>
              );
            })}
          </div>
          <span className={`${s.inline} ${s.times}`}>
            <input type="time" className={p.picker} value={hours.start} aria-label={t("patrol.set.hoursFrom")}
              onChange={(e) => TIME.test(e.target.value) && to({ start: e.target.value })} />
            <span>–</span>
            <input type="time" className={p.picker} value={hours.end} aria-label={t("patrol.set.hoursTo")}
              onChange={(e) => TIME.test(e.target.value) && to({ end: e.target.value })} />
          </span>
        </Item>
      </Card>
      <Card>
        <Item label={t("patrol.set.holidays")} hint={t("patrol.set.holidaysHint")} stack>
          <span className={s.inline}>
            <input type="date" className={p.picker} value={holiday} aria-label={t("patrol.set.holidays")}
              onChange={(e) => setHoliday(e.target.value)} />
            <button className="btn" disabled={!/^\d{4}-\d{2}-\d{2}$/.test(holiday) || hours.holidays.includes(holiday)}
              onClick={() => { to({ holidays: [...hours.holidays, holiday].sort() }); setHoliday(""); }}>
              {t("patrol.set.holidayAdd")}
            </button>
          </span>
          {hours.holidays.length > 0 && (
            <div className={s.holidays}>
              {hours.holidays.map((d) => (
                <button key={d} className={s.holiday} title={t("patrol.set.remove")}
                  onClick={() => drop(d)}>
                  {d} ✕
                </button>
              ))}
            </div>
          )}
        </Item>
      </Card>
    </>
  );
}

function Sentry({ doc, save }: PageProps) {
  const { t } = useI18n();
  const v = doc.sentry;
  const to = (upd: Partial<SentrySettings>) => save({ ...doc, sentry: { ...v, ...upd } });
  return (
    <>
      <Card>
        <Toggle label={t("patrol.set.sentryOn")} on={v.scheduled} onChange={(on) => to({ scheduled: on })} />
        <Item label={t("patrol.set.sentryHours")}
          hint={t("patrol.set.sentryWorkHours", { from: doc.hours.start, to: doc.hours.end })}>
          <span className={`${s.inline} ${s.times}`}>
            <input type="time" className={p.picker} value={v.start} aria-label={t("patrol.set.hoursFrom")}
              onChange={(e) => TIME.test(e.target.value) && to({ start: e.target.value })} />
            <span>–</span>
            <input type="time" className={p.picker} value={v.end} aria-label={t("patrol.set.hoursTo")}
              onChange={(e) => TIME.test(e.target.value) && to({ end: e.target.value })} />
          </span>
        </Item>
      </Card>
      <Card>
        <Item label={t("patrol.set.sentryWalk")}>
          <NumberField label={t("patrol.set.sentryWalk")} value={v.walk_min} lo={1} hi={120} step={1} unit={t("patrol.set.minutes")}
            onSave={(n) => to({ walk_min: n })} />
        </Item>
        <Item label={t("patrol.set.sentryRest")}>
          <NumberField label={t("patrol.set.sentryRest")} value={v.rest_min} lo={1} hi={240} step={1} unit={t("patrol.set.minutes")}
            onSave={(n) => to({ rest_min: n })} />
        </Item>
        <Item label={t("patrol.set.sentrySpacing")}>
          <NumberField label={t("patrol.set.sentrySpacing")} value={v.spacing_m} lo={1} hi={5} step={0.5} unit={t("patrol.set.metres")}
            onSave={(n) => to({ spacing_m: n })} />
        </Item>
        <Item label={t("patrol.set.sentryWall")}>
          <NumberField label={t("patrol.set.sentryWall")} value={v.wall_m} lo={0.2} hi={1} step={0.05} unit={t("patrol.set.metres")}
            onSave={(n) => to({ wall_m: n })} />
        </Item>
      </Card>
      <Card>
        <Toggle label={t("patrol.set.sentrySpeak")} on={v.speak} onChange={(on) => to({ speak: on })} />
        <Item label={t("patrol.set.sentrySay")}>
          <TextField label={t("patrol.set.sentrySay")} maxLength={200} placeholder={t("patrol.set.sentrySayDefault")} value={v.say}
            disabled={!v.speak} onSave={(say) => to({ say })} />
        </Item>
        <Toggle label={t("patrol.set.sentryMask")} on={v.mask_sent} onChange={(on) => to({ mask_sent: on })} />
      </Card>
      <p className={s.foot}>{t("patrol.set.sentryHint")}</p>
    </>
  );
}

function Guard({ doc, save }: PageProps) {
  const { t } = useI18n();
  const g = doc.guard;
  const to = (upd: Partial<GuardSettings>) => save({ ...doc, guard: { ...g, ...upd } });
  const m = t("patrol.set.metres"), sec = t("guard.set.seconds"), pct = t("guard.set.percent");
  return (
    <>
      <p className={s.lead}>{t("guard.about")}</p>
      <Card>
        <Item label={t("guard.set.learn")}>
          <NumberField label={t("guard.set.learn")} value={g.learn_s} lo={10} hi={600} step={5} unit={sec} onSave={(n) => to({ learn_s: n })} />
        </Item>
        <Item label={t("guard.set.size")}>
          <span className={s.inline}>
            <NumberField label={t("guard.set.size")} value={g.min_width} lo={0.05} hi={1} step={0.05} onSave={(n) => to({ min_width: n })} />
            <span className={s.unit}>{t("guard.set.sizeTo")}</span>
            <NumberField label={t("guard.set.size")} value={g.max_width} lo={0.2} hi={2} step={0.05} unit={m} onSave={(n) => to({ max_width: n })} />
          </span>
        </Item>
        <Item label={t("guard.set.moving")}>
          <NumberField label={t("guard.set.moving")} value={g.moving_s} lo={0.2} hi={10} step={0.1} unit={sec} onSave={(n) => to({ moving_s: n })} />
        </Item>
        <Item label={t("guard.set.gone")}>
          <NumberField label={t("guard.set.gone")} value={g.gone_s} lo={5} hi={600} step={5} unit={sec} onSave={(n) => to({ gone_s: n })} />
        </Item>
        <Item label={t("guard.set.quiet")}>
          <NumberField label={t("guard.set.quiet")} value={g.quiet_min} lo={0} hi={240} step={1} unit={t("patrol.set.minutes")} onSave={(n) => to({ quiet_min: n })} />
        </Item>
        <Item label={t("guard.set.same")}>
          <NumberField label={t("guard.set.same")} value={g.same_m} lo={0.3} hi={5} step={0.1} unit={m} onSave={(n) => to({ same_m: n })} />
        </Item>
      </Card>
      <Card>
        <Toggle label={t("guard.set.follow")} on={g.follow} onChange={(on) => to({ follow: on })} />
        <Toggle label={t("guard.set.lights")} on={g.lights} onChange={(on) => to({ lights: on })} />
        <Toggle label={t("guard.set.speak")} hint={t("guard.set.speakHint")} on={g.speak} onChange={(on) => to({ speak: on })} />
        <Toggle label={t("guard.set.mask")} on={g.mask_sent} onChange={(on) => to({ mask_sent: on })} />
      </Card>
      <Card>
        <Toggle label={t("guard.set.tellUnsure")} on={g.tell_unsure} onChange={(on) => to({ tell_unsure: on })} />
        <Toggle label={t("guard.set.mentionSure")} on={g.mention_sure} onChange={(on) => to({ mention_sure: on })} />
        <Toggle label={t("guard.set.mentionUnsure")} on={g.mention_unsure} onChange={(on) => to({ mention_unsure: on })} />
      </Card>
      <Card>
        <Item label={t("guard.set.homeAt")}>
          <NumberField label={t("guard.set.homeAt")} value={g.home_at} lo={15} hi={80} step={5} unit={pct} onSave={(n) => to({ home_at: n })} />
        </Item>
        <Item label={t("guard.set.backAt")}>
          <NumberField label={t("guard.set.backAt")} value={g.back_at} lo={40} hi={100} step={5} unit={pct} onSave={(n) => to({ back_at: n })} />
        </Item>
      </Card>
    </>
  );
}

function Events({ doc, save, compact, goNotify }: PageProps & { compact: boolean; goNotify: () => void }) {
  const { t } = useI18n();
  const [draft, setDraft] = useState({ name: "", look_for: "" });
  const name = (e: PatrolEventType) => (e.builtin && e.id in BUILTIN ? t(BUILTIN[e.id as keyof typeof BUILTIN]) : e.name);
  const change = (id: string, upd: Partial<PatrolEventType>) =>
    save({ ...doc, events: doc.events.map((e) => (e.id === id ? { ...e, ...upd } : e)) });
  const remove = (e: PatrolEventType) => {
    const at = doc.events.findIndex((x) => x.id === e.id);
    save({ ...doc, events: doc.events.filter((x) => x.id !== e.id) }, {
      said: t("patrol.set.eventRemoved", { name: e.name }),
      undo: (now) => now.events.some((x) => x.id === e.id) ? now
        : { ...now, events: [...now.events.slice(0, at), e, ...now.events.slice(at)] },
    });
  };
  const add = () => {
    if (!draft.name.trim() || !draft.look_for.trim()) return;
    save({ ...doc, events: [...doc.events, { id: newId("e"), name: draft.name.trim(), look_for: draft.look_for.trim(), live: false,
      severity: "medium", reaction: "notify", discord: true, builtin: false }] });
    setDraft({ name: "", look_for: "" });
  };
  const live = (e: PatrolEventType) => e.id === "gone" ? <span className={s.hint}>{t("patrol.set.endOnly")}</span>
    : <Switch on={e.live} label={t("patrol.set.live")} onChange={(on) => change(e.id, { live: on })} />;
  const severity = (e: PatrolEventType) => (
    <select className="field" value={e.severity} aria-label={t("patrol.set.severity")}
      onChange={(ev) => change(e.id, { severity: ev.target.value as PatrolEventType["severity"] })}>
      {SEVERITIES.map((x) => <option key={x} value={x}>{t(`patrol.ai.sev.${x}`)}</option>)}
    </select>
  );
  const reaction = (e: PatrolEventType) => (
    <select className="field" value={e.reaction} aria-label={t("patrol.set.reaction")}
      onChange={(ev) => change(e.id, { reaction: ev.target.value as PatrolEventType["reaction"] })}>
      {REACTIONS.map((x) => <option key={x} value={x}>{t(`patrol.set.react.${x}`)}</option>)}
    </select>
  );
  const discord = (e: PatrolEventType) => <Switch on={e.discord} label="Discord" onChange={(on) => change(e.id, { discord: on })} />;
  const what = (e: PatrolEventType) => (
    <>
      <div>{name(e)}</div>
      {!e.builtin && <div className={s.hint}>{e.look_for}</div>}
      {e.id === "gone" && <div className={s.hint}>{t("patrol.set.gone")}</div>}
    </>
  );
  const drop = (e: PatrolEventType) => !e.builtin && (
    <button className={p.icon} title={t("patrol.set.remove")} aria-label={t("patrol.set.remove")} onClick={() => remove(e)}>✕</button>
  );

  return (
    <>
      {!doc.discord.webhook_set && (
        <div className={s.notice} role="note">
          <span>{t("patrol.set.noWebhook")}</span>
          <button className="btn" onClick={goNotify}>{t("patrol.set.toNotify")}</button>
        </div>
      )}
      {compact ? doc.events.map((e) => (
        <Card key={e.id}>
          <div className={s.item}><div className={s.label}>{what(e)}</div>{drop(e)}</div>
          <Item label={t("patrol.set.live")}>{live(e)}</Item>
          <Item label={t("patrol.set.severity")}>{severity(e)}</Item>
          <Item label={t("patrol.set.reaction")}>{reaction(e)}</Item>
          <Item label="Discord">{discord(e)}</Item>
        </Card>
      )) : (
        <table className={s.events}>
          <thead>
            <tr><th>{t("patrol.set.event")}</th><th>{t("patrol.set.live")}</th><th>{t("patrol.set.severity")}</th>
              <th>{t("patrol.set.reaction")}</th><th>Discord</th><th /></tr>
          </thead>
          <tbody>
            {doc.events.map((e) => (
              <tr key={e.id}><td>{what(e)}</td><td>{live(e)}</td><td>{severity(e)}</td><td>{reaction(e)}</td><td>{discord(e)}</td><td>{drop(e)}</td></tr>
            ))}
          </tbody>
        </table>
      )}
      <div className={s.addEvent}>
        <input className="field" placeholder={t("patrol.set.addName")} aria-label={t("patrol.set.addName")} value={draft.name} maxLength={40}
          onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
        <input className="field" placeholder={t("patrol.set.addLook")} aria-label={t("patrol.set.addLook")} value={draft.look_for} maxLength={200}
          onChange={(e) => setDraft({ ...draft, look_for: e.target.value })} />
        <button className="btn" disabled={!draft.name.trim() || !draft.look_for.trim()} onClick={add}>{t("patrol.set.add")}</button>
      </div>
      <p className={s.foot}>{t("patrol.set.liveHint")}</p>
    </>
  );
}

function Compare({ doc, save }: PageProps) {
  const { t } = useI18n();
  const c = doc.compare;
  const to = (upd: Partial<PatrolSettings["compare"]>) => save({ ...doc, compare: { ...c, ...upd } });
  return (
    <>
      <p className={s.lead}>{t("patrol.set.compareHint")}</p>
      <Card>
        <Item label={t("patrol.set.minSize")}>
          <NumberField label={t("patrol.set.minSize")} value={Math.round(c.min_size * 100)} lo={5} hi={200} step={5}
            unit={t("patrol.set.cm")} onSave={(n) => to({ min_size: n / 100 })} />
        </Item>
        <Item label={t("patrol.set.judged")}>
          <NumberField label={t("patrol.set.judged")} value={c.judged} lo={0} hi={50} step={1} onSave={(n) => to({ judged: n })} />
        </Item>
      </Card>
      <Card>
        <Toggle label={t("patrol.set.looks")} hint={t("patrol.set.looksHint")} on={c.looks} onChange={(on) => to({ looks: on })} />
        <Toggle label={t("patrol.set.liveCmp")} hint={t("patrol.set.liveCmpHint")} on={c.live} onChange={(on) => to({ live: on })} />
        <Toggle label={t("patrol.set.persist")} hint={t("patrol.set.persistHint")} on={c.persist} onChange={(on) => to({ persist: on })} />
      </Card>
    </>
  );
}

/** What this browser shows: how the video comes and the language. Kept in this browser only. */
function Display() {
  const { t, lang, setLang } = useI18n();
  const { hello } = useRobot();
  const transport = useTransport();
  return (
    <Card>
      {hello?.webrtc && (
        <Item label={t("video.label")} hint={t("video.hint")}>
          <select className="field" value={transport} aria-label={t("video.label")}
            onChange={(e) => setTransport(e.target.value as Transport)}>
            <option value="mjpeg">{t("video.mjpeg")}</option>
            <option value="webrtc">{t("video.webrtc")}</option>
          </select>
        </Item>
      )}
      <Item label={t("lang.label")}>
        <select className="field" value={lang} aria-label={t("lang.label")} onChange={(e) => setLang(e.target.value as Lang)}>
          {LANGS.map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}
        </select>
      </Item>
    </Card>
  );
}
