import { useEffect, useState, type FormEvent } from "react";
import { api } from "../../api/rest";
import { LANGS, useI18n, type Lang } from "../../i18n";
import { useLink } from "../../state/robot";
import styles from "./login.module.css";

/** Shown when the server refuses the connection: sign in with the access token, or explain why not. */
export function Login() {
  const { t, lang, setLang } = useI18n();
  const link = useLink();
  const [token, setToken] = useState("");
  const [wrong, setWrong] = useState(false);
  const [busy, setBusy] = useState(false);
  const [available, setAvailable] = useState<boolean | null>(null);

  useEffect(() => { void api.session().then((s) => setAvailable(s?.login_available ?? false)); }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    const ok = await api.login(token);
    setBusy(false);
    if (ok) link.reconnect();
    else setWrong(true);
  };

  return (
    <main className={styles.page}>
      <form className={`glass ${styles.card}`} onSubmit={(e) => void submit(e)}>
        <h1>{t("app.title")}</h1>
        {available === false ? (
          <p className={styles.note}>{t("login.forbidden")}</p>
        ) : (
          <>
            <label className={styles.label} htmlFor="token">{t("login.token")}</label>
            <input id="token" className="field" type="password" autoComplete="current-password" autoFocus
              value={token} onChange={(e) => { setToken(e.target.value); setWrong(false); }} />
            {wrong && <p className={styles.error} role="alert">{t("login.wrong")}</p>}
            <button className="btn primary" type="submit" disabled={!token || busy}>{t("login.submit")}</button>
          </>
        )}
        <select className="field" value={lang} aria-label={t("lang.label")} onChange={(e) => setLang(e.target.value as Lang)}>
          {LANGS.map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}
        </select>
      </form>
    </main>
  );
}
