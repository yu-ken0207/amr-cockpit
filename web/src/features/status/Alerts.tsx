import { useEffect, useRef } from "react";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { isCharging, useLink, useRobot } from "../../state/robot";
import styles from "./status.module.css";

function notify(title: string, body: string) {
  if (!("Notification" in window)) return;
  if (Notification.permission === "granted") new Notification(title, { body });
  else if (Notification.permission !== "denied") void Notification.requestPermission();
}

const AWAY_SAID_S = 540; // of the ten minutes it may stand off its dock, said once the first has passed

/** Robot errors, connection problems, battery and keep-out stops. New ones also raise a browser notification.
 *  Without `openIncidents` the incidents are shown elsewhere. */
export function Alerts({ openIncidents }: { openIncidents?: () => void }) {
  const { t, note, pick } = useI18n();
  const { state, mayRun } = useRobot();
  const seen = useRef({ errors: "", autohome: "", zone: false, route: false, estop: false });
  const s = state?.status;
  const errors = s?.errors ?? [];
  const errKey = errors.map((e) => e.code).join(",");
  const auto = state?.autohome;
  const zoneAlert = state?.teleop.zone_alert ?? null;
  const routeAlert = state?.route_alert ?? null;
  const estopBy = state?.estop?.by ?? null;
  const { hello } = useRobot();
  const link = useLink();

  useEffect(() => {
    const prev = seen.current;
    if (errKey && errKey !== prev.errors) notify(t("notify.error", { code: errKey }), errors.map((e) => pick(e.texts)).join(" / "));
    if (auto?.state === "sent" && prev.autohome !== "sent") notify(t("notify.autohome"), "");
    if (zoneAlert && !prev.zone) notify(t("notify.zone"), "");
    if (routeAlert && !prev.route) notify(t("alert.route"), note(routeAlert));
    if (estopBy && !prev.estop && estopBy !== hello?.you) notify(t("notify.estop"), t("estop.hint"));
    seen.current = { errors: errKey, autohome: auto?.state ?? "", zone: !!zoneAlert, route: !!routeAlert, estop: !!estopBy };
  }, [errKey, auto?.state, zoneAlert, routeAlert, estopBy, hello?.you, errors, pick, note, t]);

  if (!state) return null;
  // anyone: who is on duty may only watch (viewers take and close incidents too)
  const items: { tone: "bad" | "warn"; title: string; text: string; action?: { label: string; run: () => void; anyone?: boolean } }[] = [];
  const inc = state.incidents;
  if (inc && inc.open > 0 && openIncidents) {
    items.push({ tone: inc.waiting > 0 ? "bad" : "warn", title: t("incident.banner", { n: inc.open }),
                 text: inc.waiting > 0 ? t("incident.bannerWaiting", { n: inc.waiting }) : t("incident.bannerTaken"),
                 action: { label: t("incident.view"), run: openIncidents, anyone: true } });
  }
  // The robot's onboard agent drives it (docs/onboard.md): the cockpit sends it nothing until the agent is back.
  const own = state.onboard;
  if (own?.on_own) {
    const since = own.since != null ? new Date(own.since * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
    items.push({ tone: "warn", title: t("alert.onboard"), text: t(own.in_control ? "alert.onboard.handing" : "alert.onboard.text", { since }),
                 action: own.in_control ? undefined : { label: t("alert.onboard.takeBack"), run: () => {
                   if (window.confirm(t("alert.onboard.confirm"))) void api.onboardTakeBack();
                 } } });
  }
  for (const e of errors) items.push({ tone: "bad", title: t("alert.error", { code: e.code }), text: pick(e.texts) || t("alert.error.fallback") });
  if (zoneAlert) items.push({ tone: "bad", title: t("alert.zone"), text: note(zoneAlert) });
  if (routeAlert) items.push({ tone: "bad", title: t("alert.route"), text: note(routeAlert) });
  for (const [k, v] of Object.entries(state.link_errors)) items.push({ tone: "warn", title: t("alert.link"), text: `${k}: ${v}` });
  const left = state.places_left.filter((p) => p.id !== "home"), dockLeft = state.places_left.some((p) => p.id === "home");
  if (left.length || dockLeft) {
    items.push({ tone: "warn", title: t("alert.placesLeft"), text: [
      left.length ? t("alert.placesLeft.drag", { names: left.map((p) => p.name).join(t("map.zone.sep")) }) : "",
      dockLeft ? t("alert.placesLeft.dock") : ""].filter(Boolean).join(" ") });
  }
  if (auto?.state === "waiting" && auto.reason) {
    items.push({ tone: "warn", title: t("alert.battery"), text: t(`alert.autohome.${auto.reason}` as const, { seconds: auto.seconds ?? 0 }) });
  } else if (auto?.state === "sent") {
    items.push({ tone: "warn", title: t("alert.battery"), text: t("alert.autohome.sent") });
  } else if (auto && auto.state !== "off" && s?.battery != null && s.battery <= auto.threshold + 5 && !isCharging(s.power)) {
    items.push({ tone: "warn", title: t("alert.battery"), text: t("alert.battery.low", { pct: s.battery, threshold: auto.threshold }) });
  }

  // Off its dock with nothing driving it, it goes home by itself: said from the first minute on, with the way to
  // keep it there; and said for as long as it has been asked to stay.
  if (auto?.stay_until != null) {
    const until = new Date(auto.stay_until * 1000).toLocaleString([], { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
    items.push({ tone: "warn", title: t("alert.stay"), text: t("alert.stay.until", { until }),
                 action: { label: t("alert.stay.off"), run: () => link.send({ t: "stay", on: false }) } });
  } else if (auto?.away_in != null && auto.away_in <= AWAY_SAID_S) {
    items.push({ tone: "warn", title: t("alert.away"), text: t("alert.away.in", { minutes: Math.max(1, Math.ceil(auto.away_in / 60)) }),
                 action: { label: t("alert.stay.on"), run: () => link.send({ t: "stay", on: true }) } });
  }

  return (
    <div className={styles.alerts} aria-live="polite">
      {items.map((a, i) => (
        <div key={i} className={`glass ${styles.alert} ${styles[a.tone]}`}>
          <b>{a.title}</b><span>{a.text}</span>
          {a.action && (mayRun || a.action.anyone) && <button className={styles.alertAction} onClick={a.action.run}>{a.action.label}</button>}
        </div>
      ))}
    </div>
  );
}
