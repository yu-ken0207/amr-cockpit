import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from "react";
import styles from "./toast.module.css";

type ToastFn = (msg: string, bad?: boolean) => void;
const ToastContext = createContext<ToastFn>(() => {});

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toast, setToast] = useState<{ msg: string; bad: boolean; show: boolean }>({ msg: "", bad: false, show: false });
  const timer = useRef<number>();
  const show = useCallback<ToastFn>((msg, bad = false) => {
    setToast({ msg, bad, show: true });
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setToast((t) => ({ ...t, show: false })), 3000);
  }, []);
  return (
    <ToastContext.Provider value={show}>
      {children}
      <div role="status" className={[styles.toast, toast.show && styles.show, toast.bad && styles.bad].filter(Boolean).join(" ")}>
        {toast.msg}
      </div>
    </ToastContext.Provider>
  );
}

export const useToast = () => useContext(ToastContext);
