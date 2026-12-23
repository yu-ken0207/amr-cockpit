import { createContext, useContext, type ReactNode } from "react";
import { useI18n } from "../i18n";
import styles from "./panel.module.css";

/** Closes the panel that is open (App.tsx has only one at a time). */
export const ClosePanel = createContext<(() => void) | null>(null);

/** 從右上角展開的玻璃面板(對講、搬家具)。 */
export function Panel({ title, children }: { title: string; children: ReactNode }) {
  const { t } = useI18n();
  const close = useContext(ClosePanel);
  return (
    <section className={`glass ${styles.panel}`} aria-label={title}>
      <header className={styles.head}>
        <h3 className={styles.title}>{title}</h3>
        {close && <button className={styles.close} title={t("panel.close")} aria-label={t("panel.close")} onClick={close}>✕</button>}
      </header>
      {children}
    </section>
  );
}
