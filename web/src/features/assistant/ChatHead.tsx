import { mdiDotsHorizontal } from "@mdi/js";
import { useEffect, useRef, useState } from "react";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { Icon } from "../../ui/Icon";
import { useChat } from "./chatState";
import styles from "./chat.module.css";

/** "⋯": rename, pin, save or delete the conversation shown. */
export function ChatMenu({ onRename }: { onRename: () => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const { mayRun } = useRobot();
  const { chat, fresh, open } = useChat();
  const [shown, setShown] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!shown) return;
    const away = (e: Event) => { if (!(e instanceof KeyboardEvent) ? !box.current?.contains(e.target as Node) : e.key === "Escape") setShown(false); };
    addEventListener("pointerdown", away);
    addEventListener("keydown", away);
    return () => { removeEventListener("pointerdown", away); removeEventListener("keydown", away); };
  }, [shown]);
  if (!chat) return null;
  const failed = (detail: string) => toast(detail === "running" ? t("chat.deleteRunning") : t("patrol.set.saveFail", { detail }), true);
  const pin = async () => {
    const { saved, detail } = await api.editChat(chat.id, { pinned: !chat.pinned });
    if (!saved) failed(detail);
  };
  const remove = async () => {
    const { saved, detail } = await api.deleteChat(chat.id);
    if (!saved) { failed(detail); return; }
    fresh();
    toast(t("chat.deleted"), false, { label: t("toast.undo"), run: () => void api.restoreChat(chat.id).then(() => open(chat.id)) });
  };
  const item = (name: string, run: () => void) => <button role="menuitem" onClick={() => { setShown(false); run(); }}>{name}</button>;
  return (
    <div className={styles.menu} ref={box}>
      <button className={styles.icon} aria-label={t("chat.more")} title={t("chat.more")} aria-expanded={shown} onClick={() => setShown(!shown)}><Icon path={mdiDotsHorizontal} /></button>
      {shown && (
        <div role="menu" className={styles.pop}>
          {mayRun && item(t("chat.rename"), onRename)}
          {mayRun && item(t(chat.pinned ? "chat.unpin" : "chat.pin"), () => void pin())}
          <a role="menuitem" href={`api/assistant/chats/${chat.id}/export`} download onClick={() => setShown(false)}>{t("chat.export")}</a>
          {mayRun && item(t("chat.delete"), () => void remove())}
        </div>
      )}
    </div>
  );
}

/** The conversation's title, a box while it is renamed. */
export function ChatTitle({ renaming, done, people = false }: { renaming: boolean; done: () => void; people?: boolean }) {
  const { t } = useI18n();
  const toast = useToast();
  const { chat } = useChat();
  const title = chat?.title || t("chat.new");
  if (renaming && chat) {
    const save = async (text: string) => {
      done();
      if (!text.trim() || text.trim() === chat.title) return;
      const { saved, detail } = await api.editChat(chat.id, { title: text.trim() });
      if (!saved) toast(t("patrol.set.saveFail", { detail }), true);
    };
    return <input className={`field ${styles.rename}`} autoFocus maxLength={60} defaultValue={chat.title} aria-label={t("chat.rename")}
      onFocus={(e) => e.target.select()} onBlur={(e) => void save(e.target.value)}
      onKeyDown={(e) => {
        if (e.nativeEvent.isComposing) return;
        if (e.key === "Enter") e.currentTarget.blur();
        if (e.key === "Escape") { e.stopPropagation(); e.currentTarget.value = chat.title; e.currentTarget.blur(); }
      }} />;
  }
  const names = [...new Set(chat?.turns.filter((m) => m.who === "person" && m.by).map((m) => m.by))];
  return <span className={styles.title}><b>{title}</b>{people && names.length > 0 && <span>{names.join(t("changed.sep"))}</span>}</span>;
}
