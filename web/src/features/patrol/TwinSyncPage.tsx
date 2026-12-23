import { useEffect, useState } from "react";
import type { TwinSyncState } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import styles from "./patrol.module.css";
import { Hint } from "../../ui/Hint";

/** The robot's twin (a simulated copy) following the real robot: both front cameras side by side (docs/sim2real.md). */
export function TwinSyncPage() {
  const { t } = useI18n();
  const [s, setS] = useState<TwinSyncState | null>(null);
  const [opened, setOpened] = useState(0); // a new value reloads the twin's stream once it is on

  useEffect(() => {
    let alive = true;
    const poll = () => void api.twinSync(true).then((x) => { if (alive && x) setS(x); });
    poll();
    const id = setInterval(poll, 2000);
    return () => { alive = false; clearInterval(id); };
  }, []);
  useEffect(() => { if (s?.state === "on") setOpened(Date.now()); }, [s?.state]);

  if (!s) return <div className={styles.sync} />;
  const act = (a: "up" | "down") => void api.twinSyncAction(a).then((x) => x && setS(x));
  return (
    <div className={styles.sync}>
      <div className={styles.setRow}>
        <span className={styles.main}>{t(`twin.state.${s.state}`)}</span>
        {s.state === "off" && <button className="btn primary" disabled={!s.configured} onClick={() => act("up")}>{t("twin.up")}</button>}
        {s.state === "on" && <button className="btn" onClick={() => act("down")}>{t("twin.down")}</button>}
      </div>
      {!s.configured && <p className={styles.hint}>{t("twin.notSet")}</p>}
      {s.failed && <pre className={styles.syncLog}>{s.failed}</pre>}
      <div className={styles.syncViews}>
        <figure>
          <img src="stream/front" alt={t("twin.real")} />
          <figcaption>{t("twin.real")}</figcaption>
        </figure>
        <figure>
          {s.state === "on" ? <img key={opened} src={`api/twin/stream/front?${opened}`} alt={t("twin.twin")} />
            : <div className={styles.syncEmpty}>{t(s.state === "starting" ? "twin.wait" : "twin.offHint")}</div>}
          <figcaption>{t("twin.twin")}</figcaption>
        </figure>
      </div>
      <Hint className={styles.hint} more={t("twin.hint.more")}>{t("twin.hint")}</Hint>
    </div>
  );
}
