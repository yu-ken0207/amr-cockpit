import {
  mdiAlertOutline, mdiBattery, mdiBatteryAlertVariantOutline, mdiBatteryCharging, mdiClipboardListOutline, mdiClipboardTextClockOutline,
  mdiCogOutline, mdiHomeOutline, mdiMessageOutline, mdiRobotOutline, mdiSteering, mdiViewGridOutline,
} from "@mdi/js";
import type { ReactNode } from "react";
import { useI18n } from "../../i18n";
import { isCharging, useFeature, useLink, useRobot } from "../../state/robot";
import { Icon, IconBox } from "../../ui/Icon";
import { whenShort } from "../home/when";
import { ICONS } from "../tasks/icons";
import { useUpcoming } from "../tasks/TasksPage";
import { useMode } from "./mode";
import { EStopBanner } from "./EStopBanner";
import { StopButton, ToLook } from "./StopButton";
import type { Page } from "./TopBar";
import styles from "./sidebar.module.css";

export const PAGE_ICON: Record<Page, string> = {
  home: mdiHomeOutline, chat: mdiMessageOutline, tasks: mdiClipboardListOutline, records: mdiClipboardTextClockOutline, drive: mdiSteering,
};

/** The left side on a computer: the robot (it opens the health page), the pages, and the settings at the bottom. */
export function Sidebar({ page, goTo, openHealth, openSettings }: {
  page: Page; goTo: (p: Page) => void; openHealth: () => void; openSettings: () => void;
}) {
  const { t } = useI18n();
  const { state, hello, mayRun, connected } = useRobot();
  const mode = useMode();
  const item = (p: Page, name: string) => (
    <button className={`${styles.item} ${page === p ? styles.on : ""}`} aria-current={page === p ? "page" : undefined} onClick={() => goTo(p)}>
      <Icon path={PAGE_ICON[p]} />{name}{p === "records" && <ToLook />}
    </button>
  );
  return (
    <aside className={styles.side}>
      <button className={styles.robot} title={t("status.hint")} onClick={openHealth}>
        <IconBox path={mdiRobotOutline} tone="on" />
        <span><b>{hello?.robot.name ?? t("app.title")}</b><span className={connected ? "" : styles.lost}>{mode}</span></span>
      </button>
      <nav>
        {item("home", t("nav.home"))}
        {(hello?.assistant || state?.assistant) && item("chat", t("nav.chat"))}
        {item("tasks", t("nav.tasks"))}
        {item("records", t("nav.records"))}
        {item("drive", t(mayRun ? "nav.drive" : "nav.watch"))}
      </nav>
      <div className={styles.space} />
      {hello?.fleet && <a className={styles.item} href="../../" title={t("fleet.back.hint")}><Icon path={mdiViewGridOutline} />{t("fleet.title")}</a>}
      <button className={styles.item} onClick={openSettings}><Icon path={mdiCogOutline} />{t("menu.settings")}</button>
    </aside>
  );
}

/** The top of a page: what it is (or, at home, how things are), who drives, and the emergency stop (stopped: the way to release it). */
export function PageHead({ children, signIn, openConnect }: { children: ReactNode; signIn: () => void; openConnect: () => void }) {
  const { t } = useI18n();
  const link = useLink();
  const { state, hello, isOwner, mayRun } = useRobot();
  const owner = state?.teleop.owner;
  return (
    <header className={styles.head}>
      <div className={styles.what}>{children}</div>
      {hello && !hello.configured && hello.user.role === "admin" && (
        <button className="btn" title={t("connect.banner.hint")} onClick={openConnect}>{t("connect.banner")}</button>
      )}
      {hello && !mayRun && !hello.user.signed_in && <button className="btn primary" onClick={signIn}>{t("login.submit")}</button>}
      {owner && (
        <button className="btn" disabled={!isOwner} title={t("owner.hint")} onClick={() => link.send({ t: "drop" })}>
          {isOwner ? t("owner.you") : state?.teleop.owner_name ? t("owner.named", { name: state.teleop.owner_name }) : t("owner.other")}
        </button>
      )}
      <StopButton large />
      <EStopBanner />
    </header>
  );
}

/** How things are, a card each: the battery, incidents nobody has closed, and the sentry. The last ones go
 *  when there is no room. */
export function Tiles({ openHealth, openTasks, openIncidents }: { openHealth: () => void; openTasks: () => void; openIncidents: () => void }) {
  const { t, lang } = useI18n();
  const { state } = useRobot();
  const next = useUpcoming()?.find((i) => i.kind === "sentry");
  const canPatrol = [useFeature("navigation"), useFeature("map")].every(Boolean);
  const hasBattery = useFeature("battery");
  const battery = state?.status?.battery;
  const charging = isCharging(state?.status?.power);
  const low = battery != null && battery <= 20;
  const open = state?.incidents?.open ?? 0;
  return (
    <>
      {hasBattery && (
        <button className={styles.tile} onClick={openHealth}>
          <IconBox path={charging ? mdiBatteryCharging : low ? mdiBatteryAlertVariantOutline : mdiBattery} tone={low ? "bad" : "ok"} />
          <span><b className="num">{battery ?? "--"}%</b><span>{t(charging ? "battery.charging" : "tile.battery")}</span></span>
        </button>
      )}
      {open > 0 && (
        <button className={styles.tile} onClick={openIncidents}>
          <IconBox path={mdiAlertOutline} tone="bad" />
          <span><b>{t("tile.incidents", { n: open })}</b><span>{t("records.open")}</span></span>
        </button>
      )}
      {canPatrol && (
        <button className={styles.tile} onClick={openTasks}>
          <IconBox path={ICONS["chip.sentry"]!} tone={state?.sentry ? "on" : ""} />
          <span><b>{t("chip.sentry")}</b>
            <span>{state?.sentry ? t("chip.sentry.live") : next ? whenShort(next.at, t("home.tomorrow"), lang) : t("tasks.off")}</span></span>
        </button>
      )}
    </>
  );
}
