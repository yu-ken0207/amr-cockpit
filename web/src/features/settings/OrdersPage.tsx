import { useEffect, useState } from "react";
import type { StandingOrder } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useToast } from "../../ui/Toast";
import { orderWhen, stepText, whyText } from "../assistant/steps";
import { Card, Item, Switch } from "./parts";
import s from "./settings.module.css";
import { Hint } from "../../ui/Hint";

/** Settings › Standing orders: what the assistant was told to do from now on (docs/assistant.md), to switch off or end. */
export function OrdersPage() {
  const { t, note, lang } = useI18n();
  const toast = useToast();
  const [orders, setOrders] = useState<StandingOrder[] | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const load = () => api.standingOrders().then((d) => { if (d) setOrders(d.orders); });
  useEffect(() => { void load(); }, []);
  if (!orders) return null;

  const done = ({ saved, detail }: { saved: unknown; detail: string }, said: string) => {
    if (saved) toast(said); else toast(t("patrol.set.saveFail", { detail }), true);
    void load();
  };
  const turn = async (o: StandingOrder, on: boolean) => {
    setOrders(orders.map((x) => (x.id === o.id ? { ...x, on } : x)));
    done(await api.switchOrder(o.id, on), t("patrol.set.saved"));
  };
  const last = (o: StandingOrder) => {
    if (!o.last) return t("orders.never");
    const at = new Date(o.last * 1000).toLocaleString(lang, { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false });
    return o.last_why ? t("orders.lastWhy", { at, why: whyText(o.last_why, t, note) }) : t("orders.last", { at });
  };

  return (
    <>
      <Hint className={s.foot} more={t("orders.intro.more")}>{t("orders.intro")}</Hint>
      {orders.length === 0 ? <p className={s.foot}>{t("orders.none")}</p> : orders.map((o) => (
        <Card key={o.id}>
          <Item label={o.text} hint={[orderWhen(o.when, t, lang), o.once && t("orders.once"), o.by && t("orders.by", { who: o.by })].filter(Boolean).join(t("sep"))}>
            <Switch on={o.on ?? true} label={o.text} onChange={(on) => void turn(o, on)} />
          </Item>
          <Item label={o.steps.map((x) => stepText(x, t, lang)).join(t("changed.sep"))} hint={last(o)}>
            <button className={`btn ${removing === o.id ? "danger" : ""}`} onBlur={() => setRemoving(null)}
              onClick={async () => { if (removing === o.id) done(await api.removeOrder(o.id), t("orders.gone")); else setRemoving(o.id); }}>
              {t(removing === o.id ? "patrol.set.removeSure" : "patrol.set.remove")}
            </button>
          </Item>
        </Card>
      ))}
    </>
  );
}
