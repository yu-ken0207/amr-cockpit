import { useEffect, useState } from "react";
import type { DeliveryRun, FindRun } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { FindResult } from "../follow/FindPanel";
import follow from "../follow/follow.module.css";
import { Panel } from "../../ui/Panel";
import type { Entry } from "./timeline";

/** One find or one delivery out of the records: what came of it. */
export function TaskRecord({ entry }: { entry: Entry }) {
  const { t, note } = useI18n();
  const [find, setFind] = useState<FindRun | null>(null);
  const [delivery, setDelivery] = useState<DeliveryRun | null>(null);
  useEffect(() => {
    setFind(null);
    setDelivery(null);
    if (entry.tag === "chip.find") void api.findRuns().then((all) => setFind(all?.find((r) => r.id === entry.id) ?? null));
    else void api.deliveryRuns().then((all) => setDelivery(all?.find((r) => r.id === entry.id) ?? null));
  }, [entry.id, entry.tag]);
  const clock = (at: number) => new Date(at * 1000).toTimeString().slice(0, 5);
  const steps: [UiKey, number | null | undefined, string][] = delivery ? [
    ["records.delivery.at.started", delivery.started, ""], ["records.delivery.at.arrived", delivery.arrived, delivery.to_name],
    ["records.delivery.at.received", delivery.received, delivery.received_by ?? t("records.delivery.byShake")], ["records.delivery.at.ended", delivery.ended, ""],
  ] : [];
  return (
    <Panel title={t(entry.tag)}>
      <div className={follow.scroll}>
        {find && <FindResult run={find} title={entry.title} />}
        {delivery && (
          <>
            <div className={follow.secHead}>{entry.title}</div>
            <div className={follow.card}>
              {steps.map(([name, at, more]) => at != null && (
                <div key={name} className={follow.row}>
                  <div className={follow.main}><div className={follow.name}>{t(name)}</div>{more && <div className={follow.sub}>{more}</div>}</div>
                  <span className="num">{clock(at)}</span>
                </div>
              ))}
            </div>
            {delivery.why && <p className={follow.hint}>{note(delivery.why)}</p>}
          </>
        )}
      </div>
    </Panel>
  );
}
