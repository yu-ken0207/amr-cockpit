import { useEffect, useRef } from "react";
import { useI18n } from "../../i18n";
import { isCharging, useRobot } from "../../state/robot";
import styles from "./status.module.css";

function notify(title: string, body: string) {
  if (!("Notification" in window)) return;
  if (Notification.permission === "granted") new Notification(title, { body });
  else if (Notification.permission !== "denied") void Notification.requestPermission();
}

/** Robot errors, connection problems, battery and keep-out stops. New ones also raise a browser notification. */
export function Alerts() {
  const { t, note, pick } = useI18n();
  const { state } = useRobot();
  const seen = useRef({ errors: "", autohome: "", zone: false, route: false, estop: false });
  const s = state?.status;
  const errors = s?.errors ?? [];
  const errKey = errors.map((e) => e.code).join(",");
  const auto = state?.autohome;
  const zoneAlert = state?.teleop.zone_alert ?? null;
  const routeAlert = state?.route_alert ?? null;
  const estopBy = state?.estop?.by ?? null;
  const { hello } = useRobot();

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
  const items: { tone: "bad" | "warn"; title: string; text: string }[] = [];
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

  return (
    <div className={styles.alerts} aria-live="polite">
      {items.map((a, i) => (
        <div key={i} className={`glass ${styles.alert} ${styles[a.tone]}`}>
          <b>{a.title}</b><span>{a.text}</span>
        </div>
      ))}
    </div>
  );
}
