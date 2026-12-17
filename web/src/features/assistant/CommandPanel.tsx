import { useEffect, useRef, useState } from "react";
import type { AssistantLive, AssistantPlan, AssistantStep, Note } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { useLink, useRobot } from "../../state/robot";
import { Panel } from "../../ui/Panel";
import { useToast } from "../../ui/Toast";
import styles from "./command.module.css";

const OWN_WHY = ["taken_over", "estop", "cancelled", "dock_failed", "route_failed", "route_stuck", "no_camera", "command_failed", "low_battery"];
const LISTEN_S = 15; // a spoken command longer than this is cut

/** One step, in words. */
export function stepText(s: AssistantStep, t: (k: UiKey, p?: Record<string, string | number>) => string): string {
  return t(`assistant.step.${s.do}` as UiKey, { name: s.name || s.place || s.route || "", text: s.text ?? "", seconds: s.seconds ?? 0 });
}

/** Say a sentence (typed or spoken), see the plan a local model made of it, and start it with one press. */
export function CommandPanel() {
  const { t, note, lang } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { state, hello, canAct, mayRun } = useRobot();
  const live = state?.assistant ?? null;
  const running = live?.state === "running";
  const [text, setText] = useState("");
  const [plan, setPlan] = useState<AssistantPlan | null>(null);
  const [busy, setBusy] = useState<"" | "thinking" | "listening" | "hearing">("");
  const input = useRef<HTMLInputElement>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const canHear = !!hello?.voice && typeof MediaRecorder !== "undefined" && !!navigator.mediaDevices?.getUserMedia;

  useEffect(() => input.current?.focus(), []);
  useEffect(() => () => recorder.current?.stop(), []);

  const ask = async (raw: string) => {
    const said = raw.trim();
    if (!said || busy) return;
    setBusy("thinking");
    setPlan(null);
    const p = await api.assistantPlan(said, lang);
    setBusy("");
    if (!p) { toast(t("assistant.offline"), true); return; }
    setPlan(p);
  };

  const listen = async () => {
    if (recorder.current) { recorder.current.stop(); return; }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      toast(t("assistant.noMic"), true);
      return;
    }
    const rec = new MediaRecorder(stream);
    const parts: Blob[] = [];
    const cut = setTimeout(() => rec.stop(), LISTEN_S * 1000);
    rec.ondataavailable = (e) => { if (e.data.size) parts.push(e.data); };
    rec.onstop = async () => {
      clearTimeout(cut);
      stream.getTracks().forEach((k) => k.stop());
      recorder.current = null;
      setBusy("hearing");
      const { saved, detail } = await api.assistantHear(new Blob(parts, { type: rec.mimeType }), lang);
      setBusy("");
      if (!saved) { toast(t(detail === "could_not_hear" ? "assistant.notHeard" : "assistant.offline"), true); return; }
      if (!saved.text) { toast(t("assistant.nothingHeard")); return; }
      setText(saved.text);
      void ask(saved.text);
    };
    recorder.current = rec;
    rec.start();
    setBusy("listening");
  };

  const start = () => {
    if (!plan?.steps.length) return;
    if (!link.act({ t: "assistant_run", steps: plan.steps })) { toast(t("toast.someoneElse"), true); return; }
    setPlan(null);
    setText("");
  };

  const why = (l: AssistantLive) => {
    if (OWN_WHY.includes(l.why)) return t(`assistant.why.${l.why}` as UiKey);
    return note({ code: l.why } as Note) || l.why;
  };

  const problem = plan?.problem && t(`assistant.problem.${plan.problem}` as UiKey);

  return (
    <Panel title={t("assistant.title")}>
      {live && (running || (!plan && !busy)) && (
        <div className={styles.live}>
          <div className={styles.liveHead}>
            <b>{t(`assistant.live.${live.state}`)}</b>
            {live.by && <span className="dim">{t("assistant.by", { name: live.by })}</span>}
          </div>
          <ol className={styles.steps}>
            {live.steps.map((s, i) => (
              <li key={i} className={i < live.at ? styles.done : i === live.at && running ? styles.now : ""}>{stepText(s, t)}</li>
            ))}
          </ol>
          {(live.state === "stopped" || live.state === "failed") && live.why && <p className={styles.why}>{why(live)}</p>}
          {running && <button className="btn danger" onClick={() => link.send({ t: "assistant_stop" })}>{t("assistant.stop")}</button>}
        </div>
      )}
      {mayRun && !running && (
        <>
          <div className="row">
            <input ref={input} className="field" maxLength={500} placeholder={t("assistant.placeholder")} value={text}
              disabled={!!busy} onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") void ask(text); }} />
            {hello?.voice && (
              <button className={`btn ${busy === "listening" ? styles.listening : ""}`} disabled={!canHear || (!!busy && busy !== "listening")}
                title={t(canHear ? "assistant.mic.hint" : "assistant.mic.secure")} aria-pressed={busy === "listening"} onClick={listen}>
                {t(busy === "listening" ? "assistant.mic.stop" : "assistant.mic")}
              </button>
            )}
            <button className="btn primary" disabled={!!busy || !text.trim()} onClick={() => void ask(text)}>{t("assistant.ask")}</button>
          </div>
          {busy && <p className="dim">{t(`assistant.busy.${busy}`)}</p>}
          {!busy && !plan && !live && <p className="dim">{t("assistant.examples")}</p>}
          {plan && (
            <div className={styles.plan}>
              {problem && <p className={styles.why}>{problem}</p>}
              {plan.reply && <p>{plan.reply}</p>}
              {plan.steps.length > 0 && (
                <>
                  <ol className={styles.steps}>{plan.steps.map((s, i) => <li key={i}>{stepText(s, t)}</li>)}</ol>
                  <div className="row">
                    <button className="btn primary" disabled={!canAct} onClick={start}>{t("assistant.start")}</button>
                    <button className="btn" onClick={() => setPlan(null)}>{t("assistant.cancel")}</button>
                  </div>
                </>
              )}
            </div>
          )}
        </>
      )}
    </Panel>
  );
}
