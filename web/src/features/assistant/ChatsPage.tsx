import { useState, type ReactNode } from "react";
import { useI18n } from "../../i18n";
import { useCaps, useFeature } from "../../state/robot";
import { CameraView } from "../cameras/CameraView";
import { LookLive, clock } from "../cameras/Still";
import type { Cameras } from "../cameras/useCameraFrames";
import { SmallMap } from "../phone/Phone";
import { StopButton } from "../status/StopButton";
import { EStopBanner } from "../status/EStopBanner";
import { ChatList } from "./ChatList";
import { ChatMenu, ChatTitle } from "./ChatHead";
import { Conversation } from "./Conversation";
import styles from "./chat.module.css";

/** The conversations on a computer: the list, the one open, and where the robot is and what it sees meanwhile. */
export function ChatsPage({ cameras: { frames, still, look }, side, alerts, openMap, drive, openModels }: {
  cameras: Cameras; side: ReactNode; alerts: ReactNode; openMap: () => void; drive: () => void; openModels?: () => void;
}) {
  const { t, lang } = useI18n();
  const front = useCaps()?.cameras.find((c) => c.role === "front");
  const hasMap = useFeature("map");
  const [renaming, setRenaming] = useState(false);
  return (
    <main className={styles.page}>
      {side}
      <ChatList title />
      <div className={styles.open}>
        <header className={styles.head}>
          <ChatTitle renaming={renaming} done={() => setRenaming(false)} people />
          <ChatMenu onRename={() => setRenaming(true)} />
          <StopButton large />
          <EStopBanner />
        </header>
        <div className={styles.beside}>
          <Conversation wide openModels={openModels} />
          <aside className={styles.robot}>
            {alerts}
            {hasMap && <><h3>{t("chat.where")}</h3><SmallMap open={openMap} /></>}
            {front && (
              <>
                <h3>{t("home.front")}{still[front.id] != null && ` ${clock(still[front.id]!, lang)}`}</h3>
                <button className={styles.camera} aria-label={t(front.id in still ? "cam.live" : "nav.drive")} onClick={front.id in still ? () => look([front.id]) : drive}>
                  <CameraView latest={() => frames.current[front.id]} />{front.id in still && <LookLive />}
                </button>
              </>
            )}
          </aside>
        </div>
      </div>
    </main>
  );
}
