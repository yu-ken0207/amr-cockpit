import { useEffect, useMemo, useState } from "react";
import type { AuditEntry } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { en } from "../../i18n/en";
import { useToast } from "../../ui/Toast";
import { Card } from "./parts";
import s from "./settings.module.css";
import { Hint } from "../../ui/Hint";

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const ACTIONS = ["", "login", "login_failed", "request", "command", "drive"] as const;

// changes over HTTP by what they change; anything else shows as the request itself
const REQUESTS: [RegExp, UiKey][] = [
  [/^\S+ \/api\/patrol\/settings$/, "audit.req.settings"],
  [/^\S+ \/api\/account\/password$/, "audit.req.password"],
  [/^\S+ \/api\/accounts(\/.*)?$/, "audit.req.accounts"],
  [/^\S+ \/api\/channels\/.+$/, "audit.req.channels"],
  [/^\S+ \/api\/zones$/, "audit.req.zones"],
  [/^\S+ \/api\/setup\/.+$/, "audit.req.setup"],
  [/^\S+ \/api\/patrol\/routes\/.+$/, "audit.req.routes"],
  [/^\S+ \/api\/incidents\/[^/]+\/take$/, "audit.req.take"],
  [/^\S+ \/api\/incidents\/[^/]+\/close$/, "audit.req.close"],
  [/^\S+ \/api\/sentry\/.+$/, "audit.req.sentry"],
  [/^GET \/api\/guard\/sessions\/[^/]+\/originals\/.+$/, "audit.req.original"],
  [/^\S+ \/api\/phone$/, "audit.req.phone"],
  [/^\S+ \/api\/asks\/.+$/, "audit.req.ask"],
  [/^\S+ \/api\/orders\/.+$/, "audit.req.orders"],
  [/^\S+ \/api\/assistant\/chats(\/.*)?$/, "audit.req.chats"],
  [/^\S+ \/api\/assistant\/(memory|ways)(\/.*)?$/, "audit.req.memory"],
  [/^\S+ \/api\/assistant\/shortcuts(\/.*)?$/, "audit.req.shortcuts"],
  [/^\S+ \/api\/assistant\/models$/, "audit.req.models"],
  [/^\S+ \/api\/places\/.+$/, "audit.req.places"],
  [/^\S+ \/api\/patrol\/runs\/.+$/, "audit.req.judged"],
  [/^\S+ \/api\/maps\/.+$/, "audit.req.maps"],
  [/^\S+ \/api\/(cute|follow|guide)\/settings$/, "audit.req.modes"],
  [/^\S+ \/api\/drives\/.+$/, "audit.req.drives"],
  [/^\S+ \/api\/fleet\/.+$/, "audit.req.fleet"],
  [/^\S+ \/api\/capture\/.+$/, "audit.req.capture"],
];

/** Who signed in, drove, started or stopped what and changed which setting, when and from where (docs/audit.md).
 *  Admins only: a week at a time by default, by person and kind, and as CSV for a security review. */
export function AuditPage() {
  const { t, lang } = useI18n();
  const toast = useToast();
  const today = new Date();
  const [from, setFrom] = useState(iso(new Date(today.getTime() - 6 * 86400_000)));
  const [to, setTo] = useState(iso(today));
  const [who, setWho] = useState("");
  const [action, setAction] = useState<(typeof ACTIONS)[number]>("");
  const [list, setList] = useState<AuditEntry[] | null>(null);
  const query = useMemo(() => {
    const q = new URLSearchParams({ from, to });
    if (who) q.set("who", who);
    if (action) q.set("action", action);
    return q.toString();
  }, [from, to, who, action]);

  useEffect(() => {
    let live = true;
    if (from > to) return;
    void api.audit(query).then((l) => { if (live) setList(l); });
    return () => { live = false; };
  }, [query, from, to]);
  const people = useMemo(() => [...new Set((list ?? []).map((e) => e.who))].filter(Boolean).sort(), [list]);

  const name = (e: AuditEntry) => e.who || (e.action === "login_failed" ? "—" : t("audit.noName"));
  const what = (e: AuditEntry): string => {
    if (e.action === "drive") {
      const d = JSON.parse(e.detail || "{}") as { from?: number; to?: number; m?: number };
      return t("audit.drive", { min: Math.max(1, Math.round(((d.to ?? 0) - (d.from ?? 0)) / 60)), m: Math.round(d.m ?? 0) });
    }
    if (e.action === "command") {
      const key = `cmd.${e.what}`;
      return key in en ? t(key as UiKey) : `audit.cmd.${e.what}` in en ? t(`audit.cmd.${e.what}` as UiKey) : e.what;
    }
    if (e.action === "request") return t(REQUESTS.find(([re]) => re.test(e.what))?.[1] ?? "audit.req.other", { what: e.what });
    return t(`audit.action.${e.action}` as UiKey);
  };
  const when = (at: number) => new Date(at * 1000).toLocaleString(lang, { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
  const saveCsv = async () => {
    const r = await fetch(`api/audit/csv?${query}`).catch(() => null);
    if (!r?.ok) { toast(t("audit.failed"), true); return; }
    const url = URL.createObjectURL(await r.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = `audit-${from}-${to}.csv`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  };

  return (
    <>
      <Card>
        <div className={s.auditFilters}>
          <label>{t("report.from")}<input type="date" className="field" value={from} max={to} onChange={(e) => e.target.value && setFrom(e.target.value)} /></label>
          <label>{t("report.to")}<input type="date" className="field" value={to} min={from} onChange={(e) => e.target.value && setTo(e.target.value)} /></label>
          <label>{t("audit.who")}
            <select className="field" value={who} onChange={(e) => setWho(e.target.value)}>
              <option value="">{t("audit.everyone")}</option>
              {people.map((p) => <option key={p} value={p}>{p}</option>)}
              {who && !people.includes(who) && <option value={who}>{who}</option>}
            </select>
          </label>
          <label>{t("audit.kind")}
            <select className="field" value={action} onChange={(e) => setAction(e.target.value as typeof action)}>
              {ACTIONS.map((a) => <option key={a} value={a}>{t(a ? `audit.action.${a}` as UiKey : "audit.all")}</option>)}
            </select>
          </label>
          <button className="btn" onClick={() => void saveCsv()}>{t("audit.csv")}</button>
        </div>
      </Card>
      {list && list.length === 0 && <p className={s.foot}>{t("audit.none")}</p>}
      {list && list.length > 0 && (
        <Card>
          <ul className={s.auditList}>
            {list.map((e) => (
              <li key={`${e.at}-${e.action}-${e.what}`} className={e.ok ? "" : s.auditRefused}>
                <span className="num dim">{when(e.at)}</span>
                <span className={s.auditWhat}><b>{name(e)}</b>{what(e)}{!e.ok && <em>{t("audit.refused")}</em>}</span>
                <span className="dim">{[e.ip, e.device].filter(Boolean).join(t("sep"))}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}
      <Hint className={s.foot} more={t("audit.hint.more")}>{t("audit.hint")}</Hint>
    </>
  );
}
