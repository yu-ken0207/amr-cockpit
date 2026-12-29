import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";
import type { Note, NoteCode } from "../api/protocol";
import { en, enNotes, type Messages, type UiKey } from "./en";
import { ja, jaNotes } from "./ja";
import { zhTW, zhTWNotes } from "./zh-TW";

export type { UiKey };
export type Lang = "en" | "ja" | "zh-TW";
export const LANGS: { id: Lang; label: string }[] = [
  { id: "en", label: "English" },
  { id: "ja", label: "日本語" },
  { id: "zh-TW", label: "繁體中文" },
];
const TABLES: Record<Lang, { ui: Messages; notes: Record<NoteCode, string> }> = {
  en: { ui: en, notes: enNotes },
  ja: { ui: ja, notes: jaNotes },
  "zh-TW": { ui: zhTW, notes: zhTWNotes },
};
const STORAGE_KEY = "amr_cockpit_lang";
type Params = Record<string, string | number>;

function detect(): Lang {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved && saved in TABLES) return saved as Lang;
  } catch { /* storage blocked */ }
  for (const tag of navigator.languages ?? [navigator.language]) {
    const t = tag.toLowerCase();
    if (t.startsWith("ja")) return "ja";
    if (t.startsWith("zh")) return "zh-TW";
    if (t.startsWith("en")) return "en";
  }
  return "en";
}

function fill(text: string, params?: Params): string {
  return params ? text.replace(/\{(\w+)\}/g, (m, k: string) => (k in params ? String(params[k]) : m)) : text;
}

/** A note without one of its details (an old record, a robot that gave none) is said without it, never with "{codes}" in it. */
export const bare = (text: string) => text.replace(/\s*[（(][^（()）]*\{\w+\}[^（()）]*[）)]/g, "").replace(/\s*\{\w+\}/g, "");

interface I18n {
  lang: Lang;
  setLang: (lang: Lang) => void;
  t: (key: UiKey, params?: Params) => string;
  note: (n: Note | null | undefined) => string;
  /** Pick the robot's own text in the current language, falling back to English or anything there is. */
  pick: (texts: Record<string, string>) => string;
}

const I18nContext = createContext<I18n | null>(null);

export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, setLangState] = useState<Lang>(detect);
  const setLang = useCallback((l: Lang) => {
    setLangState(l);
    document.documentElement.lang = l;
    try { localStorage.setItem(STORAGE_KEY, l); } catch { /* storage blocked */ }
  }, []);
  const value = useMemo<I18n>(() => {
    const table = TABLES[lang];
    return {
      lang, setLang,
      t: (key, params) => fill(table.ui[key], params),
      note: (n) => (n ? bare(fill(table.notes[n.code] ?? n.code, n.params)) : ""),
      pick: (texts) => texts[lang] || texts.en || Object.values(texts).find(Boolean) || "",
    };
  }, [lang, setLang]);
  document.documentElement.lang = lang;
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18n {
  const v = useContext(I18nContext);
  if (!v) throw new Error("useI18n needs I18nProvider");
  return v;
}
