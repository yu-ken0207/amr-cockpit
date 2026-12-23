import { useId, useState, type ReactNode } from "react";
import { useI18n } from "../i18n";
import styles from "./hint.module.css";

/** One short line on what something is; the rest of it behind "?", for whoever wants it. */
export function Hint({ children, more, className = "" }: { children: ReactNode; more: string; className?: string }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <div className={className}>
      {children}
      <button type="button" className={styles.ask} aria-label={t("help.more")} title={t("help.more")} aria-expanded={open} aria-controls={id}
        onClick={(e) => { e.stopPropagation(); setOpen(!open); }}>?</button>
      {open && <div id={id} className={styles.more} onClick={(e) => e.stopPropagation()}>{more}</div>}
    </div>
  );
}

/** What is seldom changed, folded away. */
export function Advanced({ children }: { children: ReactNode }) {
  const { t } = useI18n();
  return <details className={styles.advanced}><summary>{t("help.advanced")}</summary><div>{children}</div></details>;
}
