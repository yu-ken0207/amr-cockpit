import { useEffect, useState } from "react";
import type { AssistantLimits, AssistantModel, AssistantModels } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useToast } from "../../ui/Toast";
import { Card, Item, NumberField, TextField, Toggle } from "./parts";
import s from "./settings.module.css";
import { Advanced, Hint } from "../../ui/Hint";

type Job = "plan" | "decide" | "look" | "listen" | "judge";

/** Settings › Models (docs/assistant.md, Models): the assistant's jobs, each a server, a model and a fallback;
 *  planning may be the cloud CLI instead; and where a task stops. Saved as soon as a field is left. */
export function ModelsPage() {
  const { t } = useI18n();
  const toast = useToast();
  const [doc, setDoc] = useState<AssistantModels | null>(null);
  useEffect(() => { void api.assistantModels().then(setDoc); }, []);
  if (!doc) return null;

  const save = async (next: AssistantModels) => {
    setDoc(next);
    const { saved, detail } = await api.saveAssistantModels(next);
    if (saved) { setDoc(saved); toast(t("patrol.set.saved")); return; }
    setDoc(doc); // what is in force, not what was refused
    toast(t("patrol.set.saveFail", { detail }), true);
  };
  const job = (k: Job, change: Partial<AssistantModel>) => void save({ ...doc, [k]: { ...doc[k], ...change } });
  const limit = (change: Partial<AssistantLimits>) => void save({ ...doc, limits: { ...doc.limits, ...change } });

  const fields = (k: Job) => (
    <>
      <Item label={t("models.url")} hint={k === "plan" ? undefined : t("models.sameAsPlan")} stack>
        <TextField label={t("models.url")} value={doc[k].url} maxLength={300} placeholder={k === "plan" ? "http://192.168.1.20:11434/v1" : doc.plan.url}
          onSave={(v) => job(k, { url: v.trim() })} />
      </Item>
      <Item label={t("models.model")} stack>
        <TextField label={t("models.model")} value={doc[k].model} maxLength={200}
          placeholder={k === "judge" ? t("models.judgeNone") : k === "look" ? t("models.lookNone") : k === "decide" ? doc.plan.model : k === "listen" ? doc.plan.fallback || doc.plan.model : "gemma4:31b"}
          onSave={(v) => job(k, { model: v.trim() })} />
      </Item>
      <Advanced>
      <Item label={t("models.fallback")} hint={t("models.fallback.hint")} stack>
        <TextField label={t("models.fallback")} value={doc[k].fallback} maxLength={200} onSave={(v) => job(k, { fallback: v.trim() })} />
      </Item>
      <Item label={t("models.key")} hint={t(doc[k].key_set ? "models.key.set" : "models.key.hint")} stack>
        <input className={`field ${s.text}`} type="password" autoComplete="off" aria-label={t("models.key")}
          placeholder={doc[k].key_set ? "********" : ""} maxLength={300}
          onBlur={(e) => { const v = e.target.value.trim(); if (v) { e.target.value = ""; job(k, { api_key: v }); } }} />
      </Item>
      </Advanced>
    </>
  );

  return (
    <>
      <Hint className={s.foot} more={t("models.intro.more")}>{t("models.intro")}</Hint>
      <h4 className={s.group}>{t("models.plan")}</h4>
      <Card>
        <Item label={t("models.planner")} hint={doc.claude_here ? t("models.planner.hint") : t("models.planner.none")} more={doc.claude_here ? t("models.planner.hint.more") : undefined} stack>
          <div className={s.seg} role="radiogroup" aria-label={t("models.planner")}>
            {(["model", "claude"] as const).map((v) => (
              <button key={v} role="radio" aria-checked={doc.planner === v} className={doc.planner === v ? s.segOn : ""}
                disabled={v === "claude" && !doc.claude_here} onClick={() => void save({ ...doc, planner: v })}>
                {t(v === "model" ? "models.planner.model" : "models.planner.claude")}
              </button>
            ))}
          </div>
        </Item>
        {fields("plan")}
      </Card>
      <h4 className={s.group}>{t("models.decide")}</h4>
      <Card>{fields("decide")}</Card>
      <Hint className={s.foot} more={t("models.decide.hint.more")}>{t("models.decide.hint")}</Hint>
      <h4 className={s.group}>{t("models.look")}</h4>
      <Card>{fields("look")}</Card>
      <Hint className={s.foot} more={t("models.look.hint.more")}>{t("models.look.hint")}</Hint>
      <h4 className={s.group}>{t("models.judge")}</h4>
      <Card>{fields("judge")}</Card>
      <Hint className={s.foot} more={t("models.judge.hint.more")}>{t("models.judge.hint")}</Hint>
      <h4 className={s.group}>{t("models.listen")}</h4>
      <Card>
        <Item label={t("models.callName")} hint={t("models.callName.hint")} stack>
          <TextField label={t("models.callName")} value={doc.limits.call_name} maxLength={20} placeholder={t("models.callName.none")}
            onSave={(v) => limit({ call_name: v.trim() })} />
        </Item>
        {fields("listen")}
      </Card>
      <p className={s.foot}>{t("models.listen.hint")}</p>
      <Advanced>
      <h4 className={s.group}>{t("models.limits")}</h4>
      <Card>
        <Item label={t("models.limit.steps")}>
          <NumberField label={t("models.limit.steps")} value={doc.limits.max_steps} lo={1} hi={200} step={1} onSave={(v) => limit({ max_steps: v })} />
        </Item>
        <Item label={t("models.limit.asks")}>
          <NumberField label={t("models.limit.asks")} value={doc.limits.max_asks} lo={1} hi={500} step={1} onSave={(v) => limit({ max_asks: v })} />
        </Item>
        <Item label={t("models.limit.minutes")}>
          <NumberField label={t("models.limit.minutes")} value={doc.limits.max_minutes} lo={1} hi={1440} step={1}
            unit={t("models.unit.min")} onSave={(v) => limit({ max_minutes: v })} />
        </Item>
        <Item label={t("models.limit.answer")}>
          <NumberField label={t("models.limit.answer")} value={doc.limits.answer_s} lo={10} hi={3600} step={10}
            unit={t("models.unit.s")} onSave={(v) => limit({ answer_s: v })} />
        </Item>
        <Item label={t("models.limit.photo")} hint={t("models.limit.photo.hint")} more={t("models.limit.photo.hint.more")}>
          <NumberField label={t("models.limit.photo")} value={doc.limits.photo_hours} lo={0} hi={720} step={1}
            unit={t("models.unit.h")} onSave={(v) => limit({ photo_hours: v })} />
        </Item>
        <Toggle label={t("models.limit.tell")} hint={t("models.limit.tell.hint")} on={doc.limits.tell} onChange={(on) => limit({ tell: on })} />
        <Toggle label={t("models.limit.lookout")} hint={t("models.limit.lookout.hint")} on={doc.limits.lookout} onChange={(on) => limit({ lookout: on })} />
      </Card>
      <Hint className={s.foot} more={t("models.limits.hint.more")}>{t("models.limits.hint")}</Hint>
      </Advanced>
    </>
  );
}
