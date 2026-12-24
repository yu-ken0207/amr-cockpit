import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { AssistantChat, AssistantLive } from "../../api/protocol";
import { api } from "../../api/rest";
import { useLink, useRobot } from "../../state/robot";

export const NEW = "new"; // the conversation the next sentence starts

/** The conversation this page shows (docs/assistant.md, Conversations). All of them are everybody's; which one is open, and
 *  whether plans start by themselves in it, is this page's own. */
export interface ChatState {
  id: string; // NEW: not begun yet
  opened: boolean; // chosen from the list: it goes on, however old
  chat: AssistantChat | null;
  live: AssistantLive | null; // the plan, when it is of this conversation
  busy: AssistantLive | null; // the plan proposed or running, when it is not
  auto: boolean;
  open: (id: string) => void;
  fresh: () => void;
  setAuto: (on: boolean) => void;
}

const Context = createContext<ChatState | null>(null);
const ON = ["planning", "proposed", "running"];

export function ChatProvider({ children }: { children: ReactNode }) {
  const link = useLink();
  const { state, hello } = useRobot();
  const [chosen, setChosen] = useState<{ id: string; opened: boolean } | null>(null); // null: the one going on, whoever's
  const [auto, setAutoHere] = useState(false);
  const [chat, setChat] = useState<AssistantChat | null>(null);
  const id = chosen?.id ?? (state?.chat || NEW);
  const rev = state?.chats_rev ?? 0;
  const you = hello?.you;
  const live = state?.assistant ?? null;

  const open = useCallback((next: string) => { setChosen({ id: next, opened: true }); setAutoHere(false); }, []);
  const fresh = useCallback(() => { setChosen({ id: NEW, opened: false }); setAutoHere(false); }, []);

  useEffect(() => { // its lines, again whenever something changed
    if (id === NEW) { setChat(null); return; }
    if (!rev) return;
    let gone = false;
    void api.chat(id).then(({ saved, detail }) => {
      if (gone) return;
      if (saved) setChat(saved);
      else if (detail === "gone") { setChat(null); setChosen({ id: NEW, opened: false }); }
    });
    return () => { gone = true; };
  }, [id, rev]);

  // what is said goes into a conversation the server names: the page stays with it
  const autoNow = useRef(auto);
  autoNow.current = auto;
  useEffect(() => link.onResult((m) => {
    if (!m.ok || !m.chat) return;
    const to = m.chat;
    setChosen((was) => (was?.id === to ? was : { id: to, opened: false }));
    if (autoNow.current) link.send({ t: "assistant_mode", chat: to, auto: true });
  }), [link]);
  useEffect(() => setAutoHere(false), [you]); // connected anew: the server starts from Start again, and so does the page

  const setAuto = useCallback((on: boolean) => {
    setAutoHere(on);
    if (id !== NEW) link.send({ t: "assistant_mode", chat: id, auto: on });
  }, [id, link]);

  const here = !!live && live.chat === id;
  const value = useMemo<ChatState>(() => ({
    id, opened: !!chosen?.opened, chat: chat?.id === id ? chat : null, live: here ? live : null,
    busy: live && !here && ON.includes(live.state) ? live : null, auto, open, fresh, setAuto,
  }), [id, chosen, chat, live, here, auto, open, fresh, setAuto]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function useChat(): ChatState {
  const c = useContext(Context);
  if (!c) throw new Error("useChat needs ChatProvider");
  return c;
}

/** Tells the cockpit which conversation is on the screen: what comes of it then is not told by a notification. */
export function useViewing(id: string) {
  const link = useLink();
  const you = useRobot().hello?.you;
  useEffect(() => {
    const tell = () => link.send({ t: "assistant_view", chat: document.hidden || id === NEW ? "" : id });
    tell();
    document.addEventListener("visibilitychange", tell);
    return () => { document.removeEventListener("visibilitychange", tell); link.send({ t: "assistant_view", chat: "" }); };
  }, [id, link, you]);
}
