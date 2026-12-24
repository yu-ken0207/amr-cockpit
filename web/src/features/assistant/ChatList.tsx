import { mdiMagnify, mdiPinOutline, mdiPlus } from "@mdi/js";
import { useEffect, useState } from "react";
import type { AssistantChatInfo } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useRobot } from "../../state/robot";
import { Icon } from "../../ui/Icon";
import { whenShort } from "../home/when";
import { grouped } from "./chat";
import { useChat } from "./chatState";
import styles from "./chat.module.css";

/** All conversations: search, a new one, and each with who spoke, when, and what it waits for. */
export function ChatList({ onPick, title = false }: { onPick?: () => void; title?: boolean }) {
  const { t, lang } = useI18n();
  const { state, mayRun } = useRobot();
  const { id, open, fresh } = useChat();
  const [query, setQuery] = useState("");
  const [chats, setChats] = useState<AssistantChatInfo[] | null>(null);
  const live = state?.assistant;
  const what = `${state?.chats_rev} ${live?.chat} ${live?.state} ${live?.phase}`;
  useEffect(() => {
    let gone = false;
    const wait = setTimeout(() => void api.chats(query).then((d) => { if (d && !gone) setChats(d.chats); }), query ? 250 : 0);
    return () => { gone = true; clearTimeout(wait); };
  }, [query, what]);
  const begin = mayRun && (
    <button className={`btn primary ${styles.begin}`} onClick={() => { fresh(); onPick?.(); }}><Icon path={mdiPlus} size={20} />{t("chat.new")}</button>
  );
  const when = (at: number) => {
    const d = new Date(at * 1000), y = new Date();
    y.setDate(y.getDate() - 1);
    return `${d.toDateString() === y.toDateString() ? `${t("chat.yesterday")} ` : ""}${d.toDateString() === y.toDateString()
      ? d.toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit", hour12: false }) : whenShort(at, "", lang)}`;
  };
  return (
    <div className={styles.list}>
      {title && <header className={styles.listHead}><h2>{t("nav.chat")}</h2>{begin}</header>}
      <div className={styles.find}>
        <label><Icon path={mdiMagnify} size={20} /><input type="search" value={query} placeholder={t("chat.search")} aria-label={t("chat.search")} onChange={(e) => setQuery(e.target.value)} /></label>
        {!title && begin}
      </div>
      <div className={styles.rows}>
        {chats?.length === 0 && <p className={styles.none}>{t(query ? "chat.notFound" : "chat.none")}</p>}
        {chats && grouped(chats).map(([g, list]) => (
          <section key={g}>
            <h3>{t(`chat.${g}`)}</h3>
            {list.map((c) => (
              <button key={c.id} className={c.id === id ? styles.on : ""} aria-current={c.id === id} onClick={() => { open(c.id); onPick?.(); }}>
                <span>
                  <b>{c.pinned && <Icon path={mdiPinOutline} size={16} />}<span>{c.title}</span></b>
                  <span>{[...c.by, when(c.at)].join(t("sep"))}</span>
                  {c.found && <span>{c.found}</span>}
                </span>
                {c.tag && <i className={c.tag === "new" ? "" : styles.tagOn}>{t(`chat.tag.${c.tag}`)}</i>}
              </button>
            ))}
          </section>
        ))}
      </div>
    </div>
  );
}
