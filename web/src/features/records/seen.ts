import { useState } from "react";

const KEY = "amr_cockpit_seen";
const KEPT = 2000; // the newest looked at; records themselves go after a while too

const read = (): string[] => {
  try {
    const got: unknown = JSON.parse(localStorage.getItem(KEY) ?? "[]");
    return Array.isArray(got) ? got.filter((x): x is string => typeof x === "string") : [];
  } catch { return []; }
};

/** Which records were looked at, in this browser. */
export function useSeen(): { seen: Set<string>; see: (keys: string[]) => void } {
  const [seen, setSeen] = useState(() => new Set(read()));
  const see = (keys: string[]) => {
    const all = [...new Set([...read(), ...keys])].slice(-KEPT);
    try { localStorage.setItem(KEY, JSON.stringify(all)); } catch { /* private window: until it closes */ }
    setSeen(new Set(all));
  };
  return { seen, see };
}
