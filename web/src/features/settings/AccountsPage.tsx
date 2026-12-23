import { useEffect, useState, type FormEvent } from "react";
import type { AccountsDoc, Role } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n, type UiKey } from "../../i18n";
import { useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { Card, Item } from "./parts";
import s from "./settings.module.css";

const ROLES: Role[] = ["viewer", "operator", "admin"];
const WHY: Record<string, UiKey> = {
  bad_name: "account.badName", name_taken: "account.nameTaken", short_password: "account.shortPassword",
  no_admin_left: "account.noAdminLeft", wrong: "account.wrong",
};

/** Settings > Accounts: who this page is signed in as and their password; for an admin, everyone's accounts too. */
export function AccountsPage({ signIn }: { signIn: () => void }) {
  const { t } = useI18n();
  const user = useRobot().hello?.user;
  const [doc, setDoc] = useState<AccountsDoc | null>(null);
  const admin = user?.role === "admin";
  useEffect(() => { if (admin) void api.accounts().then(setDoc); }, [admin]);
  if (!user) return null;
  return (
    <>
      <Card>
        <Item label={user.name || t(user.signed_in ? "account.byToken" : "account.byNetwork")} hint={t(`role.${user.role}.can`)}>
          {user.signed_in ? <span className={s.unit}>{t(`role.${user.role}`)}</span>
            : (doc?.accounts.length ?? 1) > 0 && <button className="btn" onClick={signIn}>{t("login.submit")}</button>}
        </Item>
        {user.name && <OwnPassword />}
      </Card>
      {admin && doc && <Everyone doc={doc} setDoc={setDoc} me={user.name} />}
    </>
  );
}

function useSaved() {
  const { t } = useI18n();
  const toast = useToast();
  return (saved: unknown, detail: string, said = t("patrol.set.saved")) => {
    if (saved) toast(said); else toast(t("patrol.set.saveFail", { detail: WHY[detail] ? t(WHY[detail]) : detail }), true);
    return !!saved;
  };
}

function OwnPassword() {
  const { t } = useI18n();
  const tell = useSaved();
  const [open, setOpen] = useState(false);
  const [old, setOld] = useState("");
  const [next, setNext] = useState("");
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const { saved, detail } = await api.changePassword(old, next);
    if (tell(saved, detail)) { setOpen(false); setOld(""); setNext(""); }
  };
  if (!open) return <Item label={t("account.password")}><button className="btn" onClick={() => setOpen(true)}>{t("patrol.set.change")}</button></Item>;
  return (
    <form className={s.accountForm} onSubmit={(e) => void submit(e)}>
      <input className="field" type="password" autoComplete="current-password" value={old} placeholder={t("account.old")}
        aria-label={t("account.old")} onChange={(e) => setOld(e.target.value)} />
      <input className="field" type="password" autoComplete="new-password" value={next} placeholder={t("account.new")}
        aria-label={t("account.new")} onChange={(e) => setNext(e.target.value)} />
      <button className="btn primary" type="submit" disabled={!old || !next}>{t("channel.save")}</button>
    </form>
  );
}

function RoleSelect({ role, label, onChange }: { role: Role; label: string; onChange: (r: Role) => void }) {
  const { t } = useI18n();
  return (
    <select className="field" value={role} aria-label={label} onChange={(e) => onChange(e.target.value as Role)}>
      {ROLES.map((r) => <option key={r} value={r}>{t(`role.${r}`)}</option>)}
    </select>
  );
}

function Everyone({ doc, setDoc, me }: { doc: AccountsDoc; setDoc: (d: AccountsDoc) => void; me: string }) {
  const { t } = useI18n();
  const tell = useSaved();
  const [open, setOpen] = useState<string | null>(null);
  const [password, setPassword] = useState("");
  const [removing, setRemoving] = useState(false);
  const [fresh, setFresh] = useState<{ name: string; role: Role; password: string }>({ name: "", role: "operator", password: "" });
  const store = async (asked: ReturnType<typeof api.addAccount>, said?: string) => {
    const { saved, detail } = await asked;
    if (saved) setDoc(saved);
    return tell(saved, detail, said);
  };
  const show = (name: string | null) => { setOpen(name); setPassword(""); setRemoving(false); };
  const add = async (e: FormEvent) => {
    e.preventDefault();
    if (await store(api.addAccount(fresh), t("account.added", { name: fresh.name }))) setFresh({ name: "", role: "operator", password: "" });
  };
  return (
    <>
      {doc.accounts.length > 0 && (
        <Card>
          {doc.accounts.map((a) => (
            <div key={a.name} className={s.channel}>
              <Item label={a.name} hint={t(`role.${a.role}`)} onLabel={() => show(open === a.name ? null : a.name)}>
                <button className="btn" aria-expanded={open === a.name} onClick={() => show(open === a.name ? null : a.name)}>
                  {t(open === a.name ? "channel.close" : "account.edit")}
                </button>
              </Item>
              {open === a.name && (
                <form className={s.accountForm} onSubmit={(e) => {
                  e.preventDefault();
                  void store(api.changeAccount(a.name, { role: null, password })).then((ok) => { if (ok) show(null); });
                }}>
                  <RoleSelect role={a.role} label={t("account.role")}
                    onChange={(role) => void store(api.changeAccount(a.name, { role, password: null }))} />
                  {a.name !== me && (
                    <>
                      <input className="field" type="password" autoComplete="new-password" value={password} placeholder={t("account.new")}
                        aria-label={t("account.new")} onChange={(e) => setPassword(e.target.value)} />
                      <button className="btn" type="submit" disabled={!password}>{t("account.setPassword")}</button>
                    </>
                  )}
                  <button type="button" className={`btn ${removing ? "danger" : ""}`} onBlur={() => setRemoving(false)}
                    onClick={() => { if (removing) void store(api.removeAccount(a.name), t("channel.removed")); else setRemoving(true); }}>
                    {t(removing ? "patrol.set.removeSure" : "patrol.set.removeHook")}
                  </button>
                </form>
              )}
            </div>
          ))}
        </Card>
      )}
      <Card>
        <Item label={t("account.add")} hint={t("account.add.hint")} stack>
          <form className={s.accountAdd} onSubmit={(e) => void add(e)}>
            <input className="field" autoComplete="off" maxLength={40} value={fresh.name} placeholder={t("account.name")}
              aria-label={t("account.name")} onChange={(e) => setFresh({ ...fresh, name: e.target.value })} />
            <input className="field" type="password" autoComplete="new-password" value={fresh.password} placeholder={t("account.password")}
              aria-label={t("account.password")} onChange={(e) => setFresh({ ...fresh, password: e.target.value })} />
            <RoleSelect role={fresh.role} label={t("account.role")} onChange={(role) => setFresh({ ...fresh, role })} />
            <button className="btn primary" type="submit" disabled={!fresh.name.trim() || !fresh.password}>{t("patrol.set.add")}</button>
          </form>
        </Item>
      </Card>
      <Card>
        <Item label={t("account.network")} hint={t("account.network.hint")} more={t("account.network.hint.more")}>
          <RoleSelect role={doc.network_role} label={t("account.network")} onChange={(role) => void store(api.setNetworkRole(role))} />
        </Item>
      </Card>
      <dl className={s.roles}>
        {ROLES.map((r) => <div key={r}><dt>{t(`role.${r}`)}</dt><dd>{t(`role.${r}.can`)}</dd></div>)}
      </dl>
    </>
  );
}
