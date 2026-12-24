import { mdiClose, mdiMessageOutline, mdiOpenInNew, mdiPlus } from "@mdi/js";
import { useState } from "react";
import { useI18n } from "../../i18n";
import { useRobot } from "../../state/robot";
import { Icon } from "../../ui/Icon";
import { ChatList } from "./ChatList";
import { ChatMenu, ChatTitle } from "./ChatHead";
import { useChat } from "./chatState";
import { Conversation } from "./Conversation";
import column from "./assistant.module.css";
import styles from "./chat.module.css";

/** The conversation beside a page on a computer; with `onClose` a drawer over the driving view. */
export function AssistantDrawer({ onClose, openModels, openPage }: { onClose?: () => void; openModels?: () => void; openPage?: () => void }) {
  const { t } = useI18n();
  const { mayRun } = useRobot();
  const { fresh } = useChat();
  const [listing, setListing] = useState(false);
  const icon = (path: string, name: string, run: () => void, on?: boolean) => (
    <button className={`${styles.icon} ${on ? styles.pressed : ""}`} aria-label={name} title={name} aria-pressed={on} onClick={run}><Icon path={path} size={22} /></button>
  );
  return (
    <section className={`glass ${column.drawer} ${onClose ? "" : column.column}`} aria-label={t("assistant.title")}>
      <header className={styles.head}>
        {listing ? <span className={styles.title}><b>{t("chat.list")}</b></span> : <ChatTitle renaming={false} done={() => undefined} />}
        {mayRun && icon(mdiPlus, t("chat.new"), () => { fresh(); setListing(false); })}
        {icon(mdiMessageOutline, t("chat.list"), () => setListing(!listing), listing)}
        {openPage && icon(mdiOpenInNew, t("chat.openPage"), openPage)}
        {onClose && icon(mdiClose, t("assistant.hide"), onClose)}
      </header>
      {listing ? <ChatList onPick={() => setListing(false)} /> : <Conversation openModels={openModels} />}
    </section>
  );
}

/** A phone's page: the conversation over the whole screen, and the list in its place. */
export function PhoneChat({ openModels }: { openModels?: () => void }) {
  const { t } = useI18n();
  const { mayRun } = useRobot();
  const { fresh } = useChat();
  const [listing, setListing] = useState(false);
  const [renaming, setRenaming] = useState(false);
  if (listing) {
    return <div className={styles.phone}><div className={styles.tabs}><button onClick={() => setListing(false)}>‹ {t("chat.back")}</button></div><ChatList onPick={() => setListing(false)} /></div>;
  }
  return (
    <div className={styles.phone}>
      <div className={styles.tabs}>
        {renaming ? <ChatTitle renaming done={() => setRenaming(false)} /> : (
          <>
            <button onClick={() => setListing(true)}><Icon path={mdiMessageOutline} size={22} />{t("chat.list")}</button>
            <span />
            {mayRun && <button onClick={fresh}><Icon path={mdiPlus} size={22} />{t("chat.new")}</button>}
            <ChatMenu onRename={() => setRenaming(true)} />
          </>
        )}
      </div>
      <Conversation openModels={openModels} />
    </div>
  );
}
