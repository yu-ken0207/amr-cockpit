import { useCallback, useEffect, useRef, useState } from "react";
import type { ChannelInfo, ChannelKind, GuardSettings, IncidentSettings, PatrolEventType, PatrolSettings, SentrySettings, WorkHours } from "../../api/protocol";
import { api } from "../../api/rest";
import { LANGS, useI18n, type Lang, type UiKey } from "../../i18n";
import { useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { setTheme, THEMES, useTheme, type Theme } from "../../ui/theme";
import { useLayout } from "../../ui/useLayout";
import { setTransport, useTransport, type Transport } from "../cameras/transport";
import { newId } from "../patrol/patrolState";
import { AccountsPage } from "./AccountsPage";
import { AuditPage } from "./AuditPage";
import { ModelsPage } from "./ModelsPage";
import { PlacesPage } from "./PlacesPage";
import { ChannelList } from "./ChannelList";
import { NAMES } from "./channels";
import { Card, Item, NumberField, Switch, TextField, Toggle } from "./parts";
import { NONE_SAVED, saveTips } from "../tips/tips";
import { RobotSetup } from "./RobotSetup";
import { PhonePage } from "../phone/PhonePage";
import { OrdersPage } from "./OrdersPage";
import { MemoryPage, ShortcutsPage } from "./MemoryPage";
import { levels, sectionsFor, toUpdate, type Section } from "./settings";
import p from "../patrol/patrol.module.css";
import { BUILTIN_EVENTS, isBuiltinEvent } from "../patrol/events";
import s from "./settings.module.css";
import { Advanced, Hint } from "../../ui/Hint";

const SEVERITIES = ["low", "medium", "high"] as const;
const REACTIONS = ["notify", "look_closer"] as const;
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
  const save = useCallback((next: PatrolSettings, opts: { said?: string;
    undo?: (now: PatrolSettings) => PatrolSettings } = {}) => {
    latest.current = next;
    setDoc(next);
    queue.current = queue.current.then(async () => {
      const { saved, detail } = await api.savePatrolSettings(toUpdate(next, lang));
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
export function SettingsModal({ onClose, start, signIn }: { onClose: () => void; start?: Section; signIn: () => void }) {
  const { t } = useI18n();
  const { compact } = useLayout();
  const user = useRobot().hello?.user;
  const sections = sectionsFor(user?.role ?? "viewer");
  const [section, setSection] = useState<Section | null>(() => start && sections.includes(start) ? start
    : compact ? null : sections.includes("notify") ? "notify" : sections[0]!);
  const { first, more } = levels(sections);
  const [open, setOpen] = useState(() => !!section && more.includes(section));
  const { doc, save } = useSettings();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !(e.target as HTMLElement).closest("input, select, textarea")) onClose();
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [onClose]);

  const row = (k: Section) => (
    <button key={k} className={`${s.navRow} ${section === k && !compact ? s.on : ""}`} aria-current={section === k}
      onClick={() => setSection(k)}>
      <span>{t(`settings.${k}` as UiKey)}</span>{compact && <span className={s.chevron}>›</span>}
    </button>
  );
  const nav = (
    <nav className={s.nav} aria-label={t("settings.title")}>
      {first.map(row)}
      {more.length > 0 && (
        <button className={s.navRow} aria-expanded={open} onClick={() => setOpen(!open)}>
          <span>{t("patrol.tab.more")}</span><span className={`${s.chevron} ${open ? s.down : ""}`}>›</span>
        </button>
      )}
      {open && more.length > 0 && <div className={s.deeper}>{more.map(row)}</div>}
      {user?.signed_in && (
        <button className={`${s.navRow} ${s.signOut}`} onClick={() => { void api.logout().then(() => location.reload()); }}>
          {t("logout")}
        </button>
      )}
    </nav>
  );
  const page = section && (
    <div className={s.page}>
      <h3 className={s.pageTitle}>{t(`settings.${section}` as UiKey)}</h3>
      {section === "robot" ? <RobotSetup /> : section === "accounts" ? <AccountsPage signIn={signIn} /> : section === "audit" ? <AuditPage /> : section === "models" ? <ModelsPage /> : section === "places" ? <PlacesPage /> : section === "orders" ? <OrdersPage /> : section === "memory" ? <MemoryPage /> : section === "shortcuts" ? <ShortcutsPage /> : section === "display" ? <Display /> : section === "phone" ? <PhonePage /> : !doc ? null
        : section === "notify" ? <Notify doc={doc} save={save} />
          : section === "incidents" ? <Incidents doc={doc} save={save} />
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

function Notify({ doc, save }: PageProps) {
  const { t } = useI18n();
  const m = doc.messages;
  const to = (upd: Partial<PatrolSettings["messages"]>) => save({ ...doc, messages: { ...m, ...upd } });
  return (
    <>
      <ChannelList />
      <Card>
        <Item label={t("patrol.set.link")}>
          <TextField label={t("patrol.set.link")} placeholder="http://192.0.2.10:8960" value={m.link} maxLength={200}
            onSave={(v) => to({ link: v })} />
        </Item>
        <Item label={t("patrol.set.digest")} hint={t("patrol.set.digestHint")} more={t("patrol.set.digestHint.more")} onLabel={() => to({ digest: m.digest ? "" : "07:00" })}>
          <span className={s.inline}>
            {m.digest && <input type="time" className={p.picker} value={m.digest} aria-label={t("patrol.set.digest")}
              onChange={(e) => TIME.test(e.target.value) && to({ digest: e.target.value })} />}
            <Switch on={!!m.digest} label={t("patrol.set.digest")} onChange={(v) => to({ digest: v ? "07:00" : "" })} />
          </span>
        </Item>
        <Toggle label={t("patrol.set.foreign")} on={m.foreign} onChange={(v) => to({ foreign: v })} />
        <Toggle label={t("patrol.set.offline")} on={m.offline} onChange={(v) => to({ offline: v })} />
      </Card>
      <Hint className={s.foot} more={t("patrol.set.messagesHint.more")}>{t("patrol.set.messagesHint")}</Hint>
    </>
  );
}

/** Which alerts are incidents somebody takes and closes, and how they are told again while nobody has. */
function Incidents({ doc, save }: PageProps) {
  const { t } = useI18n();
  const v = doc.incidents;
  const [channels, setChannels] = useState<ChannelInfo[] | null>(null);
  useEffect(() => { void api.channels().then(setChannels); }, []);
  const to = (upd: Partial<IncidentSettings>) => save({ ...doc, incidents: { ...v, ...upd } });
  const kinds = [...doc.events.map((e) => ({ id: e.id, name: isBuiltinEvent(e.id) ? t(BUILTIN_EVENTS[e.id]) : e.name })),
    { id: "stuck", name: t("incident.kind.stuck") }];
  const ready = (channels ?? []).filter((c) => c.ready);
  return (
    <>
      <Card>
        {kinds.map((k) => (
          <Toggle key={k.id} label={k.name} on={v.kinds.includes(k.id)}
            onChange={(on) => to({ kinds: on ? [...v.kinds, k.id] : v.kinds.filter((x) => x !== k.id) })} />
        ))}
      </Card>
      <Hint className={s.foot} more={t("set.incidents.kindsHint.more")}>{t("set.incidents.kindsHint")}</Hint>
      <Card>
        <Item label={t("set.incidents.remind")}>
          <NumberField label={t("set.incidents.remind")} value={v.remind_min} lo={1} hi={120} step={1} unit={t("patrol.set.minutes")}
            onSave={(n) => to({ remind_min: n })} />
        </Item>
        <Item label={t("set.incidents.reminders")}>
          <NumberField label={t("set.incidents.reminders")} value={v.reminders} lo={0} hi={10} step={1} unit={t("set.incidents.times")}
            onSave={(n) => to({ reminders: n })} />
        </Item>
        <Item label={t("set.incidents.escalate")} hint={t("set.incidents.escalateHint")} more={t("set.incidents.escalateHint.more")}>
          <select className="field" value={v.escalate_to ?? ""} aria-label={t("set.incidents.escalate")}
            onChange={(e) => to({ escalate_to: (e.target.value || null) as ChannelKind | null })}>
            <option value="">{t("set.incidents.noEscalate")}</option>
            {ready.map((c) => <option key={c.kind} value={c.kind}>{NAMES[c.kind] ?? t("channel.webhook")}</option>)}
          </select>
        </Item>
      </Card>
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
        <Item label={t("patrol.set.hours")} hint={t("patrol.set.hoursHint")} more={t("patrol.set.hoursHint.more")} stack>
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
        <Item label={t("patrol.set.holidays")} hint={t("patrol.set.holidaysHint")} more={t("patrol.set.holidaysHint.more")} stack>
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
        <Toggle label={t("patrol.set.sentrySpeak")} on={v.speak} onChange={(on) => to({ speak: on })} />
        <Item label={t("patrol.set.sentrySay")}>
          <TextField label={t("patrol.set.sentrySay")} maxLength={200} placeholder={t("patrol.set.sentrySayDefault")} value={v.say}
            disabled={!v.speak} onSave={(say) => to({ say })} />
        </Item>
        <Toggle label={t("patrol.set.sentryMask")} on={v.mask_sent} onChange={(on) => to({ mask_sent: on })} />
      </Card>
      <Hint className={s.foot} more={t("patrol.set.sentryHint.more")}>{t("patrol.set.sentryHint")}</Hint>
      <Advanced>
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
      </Advanced>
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
      <Hint className={s.lead} more={t("guard.about.more")}>{t("guard.about")}</Hint>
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
      <Advanced>
      <Card>
        <Item label={t("guard.set.homeAt")}>
          <NumberField label={t("guard.set.homeAt")} value={g.home_at} lo={15} hi={80} step={5} unit={pct} onSave={(n) => to({ home_at: n })} />
        </Item>
        <Item label={t("guard.set.backAt")}>
          <NumberField label={t("guard.set.backAt")} value={g.back_at} lo={40} hi={100} step={5} unit={pct} onSave={(n) => to({ back_at: n })} />
        </Item>
      </Card>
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
      </Advanced>
    </>
  );
}

function Events({ doc, save, compact, goNotify }: PageProps & { compact: boolean; goNotify: () => void }) {
  const { t } = useI18n();
  const [draft, setDraft] = useState({ name: "", look_for: "" });
  const [noChannel, setNoChannel] = useState(false);
  useEffect(() => { void api.channels().then((l) => setNoChannel(!!l && !l.some((c) => c.ready && c.on))); }, []);
  const name = (e: PatrolEventType) => (e.builtin && isBuiltinEvent(e.id) ? t(BUILTIN_EVENTS[e.id]) : e.name);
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
      severity: "medium", reaction: "notify", tell: true, builtin: false }] });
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
  const tell = (e: PatrolEventType) => <Switch on={e.tell} label={t("patrol.set.tell")} onChange={(on) => change(e.id, { tell: on })} />;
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
      {noChannel && (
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
          <Item label={t("patrol.set.tell")}>{tell(e)}</Item>
        </Card>
      )) : (
        <table className={s.events}>
          <thead>
            <tr><th>{t("patrol.set.event")}</th><th>{t("patrol.set.live")}</th><th>{t("patrol.set.severity")}</th>
              <th>{t("patrol.set.reaction")}</th><th>{t("patrol.set.tell")}</th><th /></tr>
          </thead>
          <tbody>
            {doc.events.map((e) => (
              <tr key={e.id}><td>{what(e)}</td><td>{live(e)}</td><td>{severity(e)}</td><td>{reaction(e)}</td><td>{tell(e)}</td><td>{drop(e)}</td></tr>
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
      <Hint className={s.foot} more={t("patrol.set.liveHint.more")}>{t("patrol.set.liveHint")}</Hint>
    </>
  );
}

function Compare({ doc, save }: PageProps) {
  const { t } = useI18n();
  const c = doc.compare;
  const to = (upd: Partial<PatrolSettings["compare"]>) => save({ ...doc, compare: { ...c, ...upd } });
  return (
    <>
      <Hint className={s.lead} more={t("patrol.set.compareHint.more")}>{t("patrol.set.compareHint")}</Hint>
      <Card>
        <Toggle label={t("patrol.set.looks")} hint={t("patrol.set.looksHint")} more={t("patrol.set.looksHint.more")} on={c.looks} onChange={(on) => to({ looks: on })} />
        <Toggle label={t("patrol.set.liveCmp")} hint={t("patrol.set.liveCmpHint")} more={t("patrol.set.liveCmpHint.more")} on={c.live} onChange={(on) => to({ live: on })} />
        <Toggle label={t("patrol.set.persist")} hint={t("patrol.set.persistHint")} more={t("patrol.set.persistHint.more")} on={c.persist} onChange={(on) => to({ persist: on })} />
      </Card>
      <Advanced>
      <Card>
        <Item label={t("patrol.set.minSize")}>
          <NumberField label={t("patrol.set.minSize")} value={Math.round(c.min_size * 100)} lo={5} hi={200} step={5}
            unit={t("patrol.set.cm")} onSave={(n) => to({ min_size: n / 100 })} />
        </Item>
        <Item label={t("patrol.set.judged")}>
          <NumberField label={t("patrol.set.judged")} value={c.judged} lo={0} hi={50} step={1} onSave={(n) => to({ judged: n })} />
        </Item>
      </Card>
      </Advanced>
    </>
  );
}

/** What this browser shows: how the video comes and the language. Kept in this browser only. */
function Display() {
  const { t, lang, setLang } = useI18n();
  const toast = useToast();
  const { hello } = useRobot();
  const transport = useTransport();
  const theme = useTheme();
  return (
    <Card>
      <Item label={t("theme.label")}>
        <select className="field" value={theme} aria-label={t("theme.label")} onChange={(e) => setTheme(e.target.value as Theme)}>
          {THEMES.map((k) => <option key={k} value={k}>{t(`theme.${k}`)}</option>)}
        </select>
      </Item>
      {hello?.webrtc && (
        <Item label={t("video.label")} hint={t("video.hint")} more={t("video.hint.more")}>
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
      <Item label={t("tips.label")} hint={t("tips.hint")}>
        <button className="btn" onClick={() => { saveTips(NONE_SAVED); toast(t("tips.again")); }}>{t("tips.reset")}</button>
      </Item>
    </Card>
  );
}
