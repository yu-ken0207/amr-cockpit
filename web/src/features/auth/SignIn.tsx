import { useEffect, useState, type FormEvent } from "react";
import type { SessionInfo } from "../../api/protocol";
import { api } from "../../api/rest";
import { LANGS, useI18n, type Lang } from "../../i18n";
import { PHONE_FAILED } from "../phone/signIn";
import styles from "./login.module.css";

/** Sign in with an account, or with the access token; or why neither is possible. Shown when the server asks for it,
 *  and from the settings (`onCancel`) on a network that may look without signing in. Of a robot's page, or of the
 *  fleet page, which has no robot to connect to. */
export function SignIn({ onSignedIn, onCancel }: { onSignedIn: () => void; onCancel?: () => void }) {
  const { t, lang, setLang } = useI18n();
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [withToken, setWithToken] = useState(false);
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<"login.wrong" | "login.wrongAccount" | "login.wait" | null>(null);
  const [busy, setBusy] = useState(false);
  const [phoneFailed] = useState(() => sessionStorage.getItem(PHONE_FAILED) === "1");

  useEffect(() => sessionStorage.removeItem(PHONE_FAILED), []);
  useEffect(() => {
    void api.session().then((s) => {
      setSession(s ?? { user: null, accounts: false, token: false, fleet_page: false, name: null });
      setWithToken(!!s && !s.accounts);
    });
  }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    const { saved, detail } = await api.login(withToken ? "" : name.trim(), password);
    setBusy(false);
    if (saved) { onSignedIn(); return; }
    setError(detail === "too_many" ? "login.wait" : withToken ? "login.wrong" : "login.wrongAccount");
  };

  return (
    <main className={styles.page}>
      <form className={`glass ${styles.card}`} onSubmit={(e) => void submit(e)}>
        <h1>{t("app.title")}</h1>
        {phoneFailed && <p className={styles.error} role="alert">{t("phone.linkFailed")}</p>}
        {session?.name && <p className={styles.note}>{t("login.otherName", { name: session.name })}</p>}
        {session && !session.accounts && !session.token ? (
          !session.name && <p className={styles.note}>{t("login.forbidden")}</p>
        ) : session && (
          <>
            {!withToken && (
              <>
                <label className={styles.label} htmlFor="name">{t("account.name")}</label>
                <input id="name" className="field" autoComplete="username" autoCapitalize="none" autoFocus maxLength={40}
                  value={name} onChange={(e) => { setName(e.target.value); setError(null); }} />
              </>
            )}
            <label className={styles.label} htmlFor="password">{t(withToken ? "login.token" : "account.password")}</label>
            <input id="password" className="field" type="password" autoComplete="current-password" autoFocus={withToken}
              value={password} onChange={(e) => { setPassword(e.target.value); setError(null); }} />
            {error && <p className={styles.error} role="alert">{t(error)}</p>}
            <button className="btn primary" type="submit" disabled={!password || (!withToken && !name.trim()) || busy}>{t("login.submit")}</button>
            {session.accounts && session.token && (
              <button className="btn" type="button" onClick={() => { setWithToken(!withToken); setPassword(""); setError(null); }}>
                {t(withToken ? "login.useAccount" : "login.useToken")}
              </button>
            )}
          </>
        )}
        {onCancel && <button className="btn" type="button" onClick={onCancel}>{t("login.cancel")}</button>}
        <select className="field" value={lang} aria-label={t("lang.label")} onChange={(e) => setLang(e.target.value as Lang)}>
          {LANGS.map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}
        </select>
      </form>
    </main>
  );
}
