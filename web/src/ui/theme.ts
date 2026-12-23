import { useSyncExternalStore } from "react";

export const THEMES = ["system", "light", "dark"] as const;
export type Theme = (typeof THEMES)[number];
const KEY = "amr_cockpit_theme";
const dark = typeof matchMedia === "function" ? matchMedia("(prefers-color-scheme: dark)") : null;
const listeners = new Set<() => void>();
let overCamera = false; // driving: the controls are on the camera picture, always the dark glass

const read = (): Theme => {
  try { return THEMES.find((t) => t === localStorage.getItem(KEY)) ?? "system"; } catch { return "system"; }
};
let theme = read();

function apply() {
  if (typeof document === "undefined") return;
  document.documentElement.dataset.theme = overCamera ? "drive" : theme === "system" ? (dark?.matches ? "dark" : "light") : theme;
}
dark?.addEventListener("change", apply);
apply();

export function setTheme(next: Theme) {
  theme = next;
  try { localStorage.setItem(KEY, next); } catch { /* private window: until it closes */ }
  apply();
  listeners.forEach((f) => f());
}

export function setOverCamera(on: boolean) { overCamera = on; apply(); }

/** Light, dark or as the system has it, kept in this browser (styles/global.css has the colours). */
export const useTheme = () => useSyncExternalStore((f) => { listeners.add(f); return () => listeners.delete(f); }, () => theme);
