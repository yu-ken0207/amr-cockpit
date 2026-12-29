import { useI18n } from "../../i18n";
import { useLink } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { useMapState, useRouteSummary } from "./mapState";
import styles from "./map.module.css";

/** While the robot drives itself: where to, how far, how long; Stop cancels. */
export function NavBanner() {
  const { t } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { nav, route } = useMapState();
  const summary = useRouteSummary();
  if (!nav) return null;
  return (
    <div className={`glass ${styles.banner}`} role="status">
      <div className={styles.arrow} aria-hidden>➤</div>
      <div className={styles.bannerText}>
        <b>{nav.home ? nav.name : t("nav.to", { name: nav.name })}</b>
        <span>
          {route ? summary(route) : "…"}
          {nav.legs && nav.legs > 1 ? `${t("sep")}${t("nav.leg", { leg: nav.leg ?? 1, legs: nav.legs })}` : ""}
        </span>
      </div>
      <button className="btn" onClick={() => { if (!link.act({ t: "cancel" })) toast(t("toast.someoneElse"), true); }}>{t("nav.cancel")}</button>
    </div>
  );
}
