import { useEffect, useRef, useState } from "react";
import { useI18n } from "../../i18n";
import { useFeature, useLink, useRobot, useStatic } from "../../state/robot";
import { Panel } from "../../ui/Panel";
import { useToast } from "../../ui/Toast";
import styles from "./talk.module.css";

const PHRASES = ["talk.p1", "talk.p2", "talk.p3", "talk.p4"] as const;

/** Make the robot say something out loud. */
export function TalkPanel() {
  const { t } = useI18n();
  const link = useLink();
  const toast = useToast();
  const { isOwner } = useRobot();
  const { volume: initial } = useStatic();
  const hasVolume = useFeature("volume");
  const [text, setText] = useState("");
  const [volume, setVolume] = useState(initial ?? 0);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => { if (initial != null) setVolume(initial); }, [initial]);
  useEffect(() => input.current?.focus(), []);

  const speak = (raw: string) => {
    const said = raw.trim();
    if (!said) return;
    if (!isOwner) { toast(t("toast.takeControl"), true); return; }
    if (hasVolume && volume === 0) toast(t("toast.volumeZero"));
    link.send({ t: "speak", text: said });
    toast(t("toast.say", { text: said }));
  };

  return (
    <Panel title={t("talk.title")}>
      <div className={styles.phrases}>
        {PHRASES.map((p) => <button key={p} className={styles.phrase} onClick={() => speak(t(p))}>{t(p)}</button>)}
      </div>
      <div className="row">
        <input ref={input} className="field" maxLength={200} placeholder={t("talk.placeholder")} value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") { speak(text); setText(""); } }} />
        <button className="btn primary" disabled={!isOwner} onClick={() => { speak(text); setText(""); }}>{t("talk.say")}</button>
      </div>
      {hasVolume && (
        <label className={styles.volume}>
          {t("talk.volume")}
          <input type="range" min={0} max={10} step={1} value={volume} disabled={!isOwner}
            onChange={(e) => { setVolume(+e.target.value); link.send({ t: "volume", v: +e.target.value }); }} />
          <b className="num">{volume}</b>
        </label>
      )}
    </Panel>
  );
}
