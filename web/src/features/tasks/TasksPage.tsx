import { useEffect, useState, type ReactNode } from "react";
import type { PatrolRoute, PatrolSettings, StandingOrder, UpcomingItem } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { useFeature, useRobot } from "../../state/robot";
import { IconBox } from "../../ui/Icon";
import { useToast } from "../../ui/Toast";
import { orderWhen } from "../assistant/steps";
import { whenShort } from "../home/when";
import { usePatrol } from "../patrol/patrolState";
import { Switch } from "../settings/parts";
import { toUpdate } from "../settings/settings";
import type { PanelName } from "../status/TopBar";
import { ICONS, NAME_OF } from "./icons";
import styles from "./tasks.module.css";

type Panel = Exclude<PanelName, null | "assistant">;
type Open = "patrol" | Panel;
interface Task { open: Open; name: UiKey; hint: UiKey; live: UiKey | null; next?: UpcomingItem["kind"] }

interface Props {
  running: ReactNode; // the banners of what is going on, or nothing
  open: (what: Open) => void;
  edit: (kind: UpcomingItem["kind"]) => void; // where a schedule is changed
}

/** The tasks: what is going on, what can be started (those seldom used under More), and what starts by itself. */
export function TasksPage({ running, open, edit }: Props) {
  const { t, lang } = useI18n();
  const { state } = useRobot();
  const [more, setMore] = useState(false);
  const patrols = [useFeature("navigation"), useFeature("map")].every(Boolean);
  const has = { shelves: useFeature("shelves"), follow: useFeature("follow"), guide: useFeature("guide"), cute: useFeature("cute"), speech: useFeature("speech") };
  const upcoming = useUpcoming();
  const often: Task[] = [
    ...(patrols ? [
      { open: "patrol", name: "chip.patrol", hint: "tasks.patrol.hint", live: state?.patrol ? "chip.patrol.live" : null, next: "patrol" },
      { open: "sentry", name: "chip.sentry", hint: "chip.sentry.hint", live: state?.sentry ? "chip.sentry.live" : null, next: "sentry" },
      { open: "guard", name: "chip.guard", hint: "chip.guard.hint", live: state?.guard ? (state.guard.phase === "going_home" ? "mode.guard.home" : "chip.guard.live") : null },
      { open: "find", name: "chip.find", hint: "chip.find.hint", live: state?.find ? "chip.find.live" : null },
    ] as const : []),
    ...(has.shelves ? [{ open: "shelf", name: "chip.shelf", hint: "chip.shelf.hint", live: state?.delivery ? "chip.shelf.delivering" : null } as const] : []),
    ...(has.guide ? [{ open: "guide", name: "chip.guide", hint: "chip.guide.hint", live: state?.guide ? "chip.guide.live" : null } as const] : []),
  ];
  const seldom: Task[] = [
    ...(has.follow ? [{ open: "follow", name: "chip.follow", hint: "chip.follow.hint", live: state?.follow ? "chip.follow.live" : null } as const] : []),
    ...(has.cute ? [{ open: "cute", name: "chip.cute", hint: "chip.cute.hint", live: state?.cute ? "chip.cute" : null } as const] : []),
    ...(has.speech ? [{ open: "talk", name: "chip.talk", hint: "chip.talk.hint", live: null } as const] : []),
  ];
  const card = (k: Task) => {
    const next = !k.live && k.next ? upcoming?.find((i) => i.kind === k.next) : null;
    return (
      <button key={k.open} className={`glass ${styles.task} ${k.live ? styles.live : ""}`} onClick={() => open(k.open)}>
        <IconBox path={ICONS[k.name]!} tone={k.live ? "on" : ""} />
        <span><b>{t(k.live ?? k.name)}</b>
          <span>{next ? t("tasks.next", { at: whenShort(next.at, t("home.tomorrow"), lang) }) : t(k.hint)}</span></span>
      </button>
    );
  };
  return (
    <div className={styles.page}>
      <h2 className={styles.nowTitle}>{t("tasks.now")}</h2>
      <div className={styles.now}>{running}</div>
      <h2>{t("tasks.start")}</h2>
      <div className={styles.grid}>
        {often.map(card)}
        {more && seldom.map(card)}
      </div>
      {seldom.length > 0 && (
        <button className={`btn ${styles.more}`} aria-expanded={more} onClick={() => setMore(!more)}>{t(more ? "tasks.less" : "patrol.tab.more")}</button>
      )}
      <h2>{t("tasks.byItself")}</h2>
      <Schedules upcoming={upcoming} edit={edit} />
    </div>
  );
}

/** What the robot does next by itself (upcoming.py on the server), asked again as time goes by and things change. */
export function useUpcoming(changed = 0): UpcomingItem[] | null {
  const { state } = useRobot();
  const [items, setItems] = useState<UpcomingItem[] | null>(null);
  const key = [state?.patrol?.run, state?.sentry?.session, state?.sentry_once?.at, state?.records_rev, state?.assistant?.state, changed].join("|");
  useEffect(() => {
    const load = () => void api.upcoming().then((got) => { if (got) setItems(got.items); });
    load();
    const id = setInterval(load, 60_000);
    return () => clearInterval(id);
  }, [key]);
  return items;
}

/** Patrols with times, the sentry's hours, standing orders and capture plans: each on or off, and where it is changed. */
function Schedules({ upcoming, edit }: { upcoming: UpcomingItem[] | null; edit: Props["edit"] }) {
  const { t, lang } = useI18n();
  const toast = useToast();
  const { state, hello, mayRun } = useRobot();
  const { routes, save } = usePatrol();
  const [orders, setOrders] = useState<StandingOrder[]>([]);
  const [settings, setSettings] = useState<PatrolSettings | null>(null);
  const canPatrol = useFeature("navigation");
  const admin = hello?.user.role === "admin";
  const planned = state?.assistant?.state;
  useEffect(() => {
    void api.standingOrders().then((d) => { if (d) setOrders(d.orders); });
    void api.patrolSettings().then((d) => { if (d) setSettings(d); });
  }, [planned]);

  const failed = () => toast(t("tasks.saveFailed"), true);
  const turnRoute = async (r: PatrolRoute, on: boolean) => { if (!(await save({ ...r, schedule: { ...r.schedule, enabled: on } }))) failed(); };
  const turnOrder = async (o: StandingOrder, on: boolean) => {
    const { saved } = await api.switchOrder(o.id, on);
    if (saved) setOrders((all) => all.map((x) => (x.id === o.id ? saved : x))); else failed();
  };
  const turnSentry = async (on: boolean) => {
    const now = await api.patrolSettings(); // the newest: it is stored whole
    const { saved } = now ? await api.savePatrolSettings(toUpdate({ ...now, sentry: { ...now.sentry, scheduled: on } }, lang)) : { saved: null };
    if (saved) setSettings(saved); else failed();
  };
  const row = (key: string, kind: UpcomingItem["kind"], when: string, what: string, on: boolean, turn?: (on: boolean) => void, why = "") => (
    <div key={key} className={styles.row}>
      <button className={styles.what} onClick={() => edit(kind)}>
        <IconBox path={ICONS[NAME_OF[kind]]!} />
        <span><b>{what}</b><span>{when}{why && <em>{why}</em>}</span></span>
      </button>
      {turn && <Switch on={on} label={what} onChange={turn} />}
    </div>
  );
  const time = (s: { times: string[]; days: number[] }) => orderWhen({ kind: "time", times: s.times, days: s.days, date: null, hours: "any", below: null }, t, lang);
  const s = settings?.sentry;
  const rows = [
    ...routes.filter((r) => r.schedule.times.length > 0).map((r) => row(r.id, "patrol", time(r.schedule), r.name, r.schedule.enabled,
      mayRun && (r.validated || r.schedule.enabled) ? (on) => void turnRoute(r, on) : undefined, r.validated ? "" : t("patrol.status.needsTrial"))),
    ...(s && canPatrol ? [row("sentry", "sentry", t("tasks.sentryHours", { start: s.start, end: s.end }), t("chip.sentry"), s.scheduled,
      admin ? (on) => void turnSentry(on) : undefined, s.scheduled || admin ? "" : t("tasks.off"))] : []),
    ...orders.map((o) => row(o.id, "order", orderWhen(o.when, t, lang), o.text, o.on, mayRun ? (on) => void turnOrder(o, on) : undefined)),
    ...(upcoming ?? []).filter((i) => i.kind === "capture").map((i) => row(i.id, "capture", whenShort(i.at, t("home.tomorrow"), lang), i.name, true)),
  ];
  return <div className={`glass ${styles.rows}`}>{rows.length ? rows : <p>{t("home.next.none")}</p>}</div>;
}
