import type { ReactNode } from "react";
import styles from "./panel.module.css";

/** 從右上角展開的玻璃面板(對講、搬家具)。 */
export function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className={`glass ${styles.panel}`} aria-label={title}>
      <h3 className={styles.title}>{title}</h3>
      {children}
    </section>
  );
}
