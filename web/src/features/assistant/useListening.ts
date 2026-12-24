import { useCallback, useEffect, useRef, useState } from "react";
import type { AssistantOverheard } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { openMic, Utterances, Waiting, wav } from "./listen";

const OPEN_MS = 20_000; // as long as the cockpit takes sentences without the name after it was called (addressed.py)
const ASK_MS = 30_000; // a question whether it was for the robot goes away unanswered

export interface Listening {
  state: "off" | "starting" | "on";
  name: string; // what the robot answers to
  open: boolean; // no name needed now
  ask: AssistantOverheard | null; // was that for the robot?
  answer: (yes: boolean) => void;
  toggle: () => void;
}

/** Listening all the time (docs/assistant.md): what the microphone hears goes to the cockpit utterance by utterance, and `say` is
 *  given what was for the robot. It ends with the switch, the page, a hidden tab, the link or the microphone. `hold`: not now,
 *  the microphone button is recording. */
export function useListening(hold: boolean, say: (heard: AssistantOverheard) => void): Listening {
  const { t, lang } = useI18n();
  const toast = useToast();
  const { hello, connected, state: robot } = useRobot();
  const [state, setState] = useState<Listening["state"]>("off");
  const [name, setName] = useState("");
  const [called, setCalled] = useState(0); // counts the times it was called; 0: not lately
  const [ask, setAsk] = useState<AssistantOverheard | null>(null);
  const run = useRef<{ close: () => void } | null>(null); // the listening going on; another or null: that one is over
  const planning = robot?.assistant?.state === "planning";
  const later = useRef<AssistantOverheard[]>([]); // said while the assistant was still planning
  const now = useRef({ hold, say, planning, lang, page: "" });
  now.current = { hold, say, planning, lang, page: hello?.you ?? "" };

  const end = useCallback((why?: UiKey) => {
    if (!run.current) return;
    run.current.close();
    run.current = null;
    later.current = [];
    setState("off");
    setAsk(null);
    setCalled(0);
    if (why) toast(t(why), true);
  }, [t, toast]);

  const take = (got: AssistantOverheard) => {
    if (got.outcome === "stop") { later.current = []; setAsk(null); toast(t("listen.stopped")); }
    if (got.outcome === "called" || got.outcome === "said") setCalled((n) => n + 1);
    if (got.outcome === "ask") setAsk(got);
    if (got.outcome === "said") give(got);
  };
  const give = (got: AssistantOverheard) => { if (now.current.planning) later.current.push(got); else now.current.say(got); };
  const taken = useRef(take);
  taken.current = take;

  const start = async () => {
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) { toast(t("assistant.mic.secure"), true); return; }
    const mine = { close: () => {} };
    run.current = mine;
    setState("starting");
    const on = () => run.current === mine;
    const waiting = new Waiting();
    const ears = new Utterances();
    let ready = false, sending = false;
    const send = async () => {
      if (sending) return;
      sending = true;
      for (let u = waiting.next(); u && on(); u = waiting.next()) {
        const { saved } = await api.assistantOverhear(wav(u), now.current.page, now.current.lang);
        if (!on()) return;
        if (!saved) { end("listen.failed"); return; } // it would not hear a stop either: better to say so
        taken.current(saved);
      }
      sending = false;
    };
    let close: () => void;
    try {
      close = await openMic((s) => {
        if (!ready || now.current.hold) return;
        const got = ears.feed(s);
        got.forEach((u) => waiting.add(u));
        if (got.length) void send();
      }, () => { if (on()) end("listen.micGone"); });
    } catch {
      if (on()) end("assistant.noMic");
      return;
    }
    if (!on()) { close(); return; } // switched off while the browser asked
    mine.close = close;
    const { saved } = await api.assistantOverhear(null, now.current.page, now.current.lang); // the models get ready
    if (!on()) return;
    if (!saved) { end("listen.failed"); return; }
    ready = true;
    setName(saved.name);
    setState("on");
  };

  useEffect(() => { if (!connected) end("listen.lost"); }, [connected, end]);
  useEffect(() => {
    const hidden = () => { if (document.hidden) end(); };
    document.addEventListener("visibilitychange", hidden);
    return () => document.removeEventListener("visibilitychange", hidden);
  }, [end]);
  useEffect(() => () => { run.current?.close(); run.current = null; }, []);
  useEffect(() => {
    if (!called) return;
    const id = setTimeout(() => setCalled(0), OPEN_MS);
    return () => clearTimeout(id);
  }, [called]);
  useEffect(() => {
    if (!ask) return;
    const id = setTimeout(() => setAsk(null), ASK_MS);
    return () => clearTimeout(id);
  }, [ask]);
  useEffect(() => { // one at a time: each sentence is planned before the next
    const next = planning ? undefined : later.current.shift();
    if (next) now.current.say(next);
  }, [planning]);

  return {
    state, name, open: called > 0 || robot?.assistant?.state === "running", ask,
    answer: (yes) => { if (yes && ask) give(ask); setAsk(null); },
    toggle: () => { if (run.current) end(); else void start(); },
  };
}
