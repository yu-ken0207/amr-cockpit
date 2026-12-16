import { useEffect, useState } from "react";
import type { ChannelInfo, ChannelKind, ChannelUpdate, TelegramChat } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { useToast } from "../../ui/Toast";
import { Card, Item, Switch } from "./parts";
import { mentions, NAMES, PLACEHOLDER, targets } from "./channels";
import s from "./settings.module.css";

/** Where messages go: one line a channel, the open one with what it needs. Saved when Save is pressed, as a token and
 *  whom it is for only make sense together. */
export function ChannelList() {
  const { t } = useI18n();
  const toast = useToast();
  const [list, setList] = useState<ChannelInfo[] | null>(null);
  const [open, setOpen] = useState<ChannelKind | null>(null);
  useEffect(() => { void api.channels().then(setList); }, []);
  const put = async (c: ChannelInfo, u: Partial<ChannelUpdate>) => {
    const { saved, detail } = await api.saveChannel(c.kind, { secret: null, on: c.on, mention: c.mention, target: c.target, ...u });
    if (saved) { setList(saved); toast(t("patrol.set.saved")); return true; }
    const known = { bad_secret: "channel.badSecret", bad_target: "channel.badTarget" }[detail] as UiKey | undefined;
    toast(t("patrol.set.saveFail", { detail: known ? t(known) : detail }), true);
    return false;
  };
  if (!list) return null;
  return (
    <Card>
      {list.map((c) => {
        const name = NAMES[c.kind] ?? t("channel.webhook");
        const toggle = () => setOpen(open === c.kind ? null : c.kind);
        return (
          <div key={c.kind} className={s.channel}>
            <Item label={name} hint={c.ready ? t("patrol.set.webhookSet", { hint: c.hint }) : undefined} onLabel={toggle}>
              {c.ready && <Switch on={c.on} label={name} onChange={(on) => void put(c, { on })} />}
              <button className="btn" aria-expanded={open === c.kind} onClick={toggle}>
                {t(open === c.kind ? "channel.close" : c.ready ? "patrol.set.change" : "channel.setUp")}
              </button>
            </Item>
            {open === c.kind && <ChannelForm channel={c} put={(u) => put(c, u)}
              removed={(l) => { setList(l); setOpen(null); }} />}
          </div>
        );
      })}
    </Card>
  );
}

function ChannelForm({ channel: c, put, removed }: { channel: ChannelInfo; put: (u: Partial<ChannelUpdate>) => Promise<boolean>;
  removed: (list: ChannelInfo[]) => void }) {
  const { t } = useI18n();
  const toast = useToast();
  const [secret, setSecret] = useState("");
  const [mention, setMention] = useState(c.mention);
  const [target, setTarget] = useState(c.target);
  const [chats, setChats] = useState<TelegramChat[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState(false);
  const changed = !!secret.trim() || mention !== c.mention || target !== c.target;
  const during = async (f: () => Promise<void>) => { setBusy(true); await f(); setBusy(false); };

  const save = () => during(async () => { if (await put({ secret: secret.trim() || null, mention, target })) setSecret(""); });
  const test = () => during(async () => {
    const r = await api.testChannel(c.kind);
    if (r?.ok) toast(t("patrol.set.testOk")); else toast(t("patrol.set.testFail", { detail: r?.detail ?? "offline" }), true);
  });
  const find = () => during(async () => {
    const found = await api.telegramChats(secret.trim() || null);
    setChats(found ?? []);
    if (found?.length === 1) setTarget(found[0]!.id);
  });
  const remove = async () => {
    const list = await api.removeChannel(c.kind);
    if (list) { removed(list); toast(t("channel.removed")); }
  };

  return (
    <div className={s.channelForm}>
      <p className={s.hint}>{t(`channel.how.${c.kind}`)}</p>
      <input className={`field ${s.text}`} type="password" autoComplete="off" value={secret} aria-label={t(`channel.secret.${c.kind}`)}
        placeholder={c.ready ? t("patrol.set.webhookSet", { hint: c.hint }) : PLACEHOLDER[c.kind] ?? t(`channel.secret.${c.kind}`)}
        onChange={(e) => setSecret(e.target.value)} />
      {targets(c.kind) && (
        <span className={s.inline}>
          <input className={`field ${s.grow}`} value={target} maxLength={100} aria-label={t(`channel.target.${targets(c.kind)!}`)}
            placeholder={t(`channel.target.${targets(c.kind)!}`)} onChange={(e) => setTarget(e.target.value)} />
          {c.kind === "telegram" && (
            <button className="btn" disabled={busy || (!secret.trim() && !c.ready)} onClick={() => void find()}>{t("channel.findChat")}</button>
          )}
        </span>
      )}
      {chats && (chats.length === 0 ? <p className={s.hint}>{t("channel.noChats")}</p> : (
        <span className={s.inline}>
          {chats.map((x) => (
            <button key={x.id} className="btn" aria-pressed={target === x.id} onClick={() => setTarget(x.id)}>
              {target === x.id ? "✓ " : ""}{x.name}
            </button>
          ))}
        </span>
      ))}
      {mentions(c.kind) && (
        <input className={`field ${s.text}`} value={mention} maxLength={100} aria-label={t(`channel.mention.${mentions(c.kind)!}`)}
          placeholder={t(`channel.mention.${mentions(c.kind)!}`)} onChange={(e) => setMention(e.target.value)} />
      )}
      <span className={s.inline}>
        <button className="btn primary" disabled={busy || !changed || (!secret.trim() && !c.ready)} onClick={() => void save()}>{t("channel.save")}</button>
        <button className="btn" disabled={busy || !c.ready || changed} onClick={() => void test()}>{t("patrol.set.test")}</button>
        {c.ready && (
          <button className={`btn ${removing ? "danger" : ""}`} onClick={() => { if (removing) void remove(); else setRemoving(true); }}
            onBlur={() => setRemoving(false)}>
            {t(removing ? "patrol.set.removeSure" : "patrol.set.removeHook")}
          </button>
        )}
      </span>
    </div>
  );
}
