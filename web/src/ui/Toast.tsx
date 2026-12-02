import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from "react";
import styles from "./toast.module.css";

/** A button on the message: "Undo" after something was removed, "View" after a photo. */
export interface ToastAction { label: string; run: () => void }
type ToastFn = (msg: string, bad?: boolean, action?: ToastAction) => void;
const ToastContext = createContext<ToastFn>(() => {});
const SHOWN_MS = 3000;
const WITH_ACTION_MS = 10000; // long enough to read it and change one's mind

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toast, setToast] = useState<{ msg: string; bad: boolean; show: boolean; action?: ToastAction }>({ msg: "", bad: false, show: false });
  const timer = useRef<number>();
  const hide = useCallback(() => { window.clearTimeout(timer.current); setToast((t) => ({ ...t, show: false })); }, []);
  const show = useCallback<ToastFn>((msg, bad = false, action) => {
    setToast({ msg, bad, show: true, action });
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setToast((t) => ({ ...t, show: false })), action ? WITH_ACTION_MS : SHOWN_MS);
  }, []);
  return (
    <ToastContext.Provider value={show}>
      {children}
      <div role="status" className={[styles.toast, toast.show && styles.show, toast.bad && styles.bad, toast.action && styles.withAction]
        .filter(Boolean).join(" ")}>
        <span>{toast.msg}</span>
        {toast.action && (
          <button className={styles.action} tabIndex={toast.show ? 0 : -1}
            onClick={() => { const a = toast.action; hide(); a?.run(); }}>{toast.action.label}</button>
        )}
      </div>
    </ToastContext.Provider>
  );
}

export const useToast = () => useContext(ToastContext);
