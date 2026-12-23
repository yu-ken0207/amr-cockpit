import { useCallback, useEffect, useState } from "react";
import type { PhoneLinks } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { Card, Item } from "../settings/parts";
import styles from "./phonePage.module.css";

/** Settings › Open on a phone: a QR code that opens the cockpit on a phone, signed in as whoever is here. */
export function PhonePage() {
  const { t } = useI18n();
  const toast = useToast();
  const admin = useRobot().hello?.user?.role === "admin";
  const [links, setLinks] = useState<PhoneLinks | null>(null);
  const [pick, setPick] = useState(0);
  const [left, setLeft] = useState(0);
  const [failed, setFailed] = useState(false);

  const make = useCallback(async () => {
    const got = await api.phoneLinks();
    setFailed(!got);
    setLinks(got); setPick(0); setLeft(got?.valid_s ?? 0);
  }, []);
  useEffect(() => { void make(); }, [make]);
  useEffect(() => {
    if (left <= 0) return;
    const id = setTimeout(() => setLeft(left - 1), 1000);
    return () => clearTimeout(id);
  }, [left]);

  const link = links?.links[pick];
  const expired = !!links && left <= 0;
  return (
    <>
      <Card>
        <div className={styles.box}>
          {failed ? <p className={styles.note}>{t("phone.failed")}</p>
            : links?.local_only ? <p className={styles.note}>{t("phone.localOnly")}</p>
            : links && !link ? <p className={styles.note}>{t("phone.noAddress")}</p>
            : link && (
              <>
                <img className={`${styles.qr} ${expired ? styles.old : ""}`} src={link.qr} alt={t("phone.qr")} />
                <p className={styles.how}>{t(expired ? "phone.expired" : "phone.how", { min: Math.ceil(left / 60) })}</p>
                <code className={styles.url}>{link.url.replace(/\?phone=.*/, "")}</code>
                <p className={styles.where}>{t(link.outside ? "phone.outside" : "phone.inside")}</p>
                {links!.links.length > 1 && (
                  <div className={styles.picks} role="group" aria-label={t("phone.address")}>
                    {links!.links.map((l, i) => (
                      <button key={l.url} className={`btn ${i === pick ? "primary" : ""}`} aria-pressed={i === pick}
                        onClick={() => setPick(i)}>{l.outside ? t("phone.outsideLabel") : new URL(l.url).host}</button>
                    ))}
                  </div>
                )}
              </>
            )}
          <button className="btn" onClick={() => void make()}>{t("phone.again")}</button>
        </div>
      </Card>
      {links && links.tunnel !== "off" && links.tunnel !== "up" && (
        <div className={styles.tunnel} role="status">{t(`phone.tunnel.${links.tunnel}`)}</div>
      )}
      <Card>
        <Item label={t("phone.once")} hint={t("phone.onceHint")} more={t("phone.onceHint.more")} />
        {admin && (
          <Item label={t("phone.signOut")} hint={t("phone.signOutHint")}>
            <button className="btn" onClick={() => void api.signOutPhones().then(({ saved }) =>
              toast(t(saved ? "phone.signedOut" : "phone.signOutFail"), !saved))}>{t("phone.signOutDo")}</button>
          </Item>
        )}
      </Card>
    </>
  );
}
