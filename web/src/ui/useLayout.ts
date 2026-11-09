import { useEffect, useState } from "react";

const COMPACT = "(max-width: 760px), (max-height: 520px)"; // a phone, either way up
const NARROW = "(max-width: 1100px)"; // too narrow for every button on the top bar
const TOUCH = "(pointer: coarse)";

const query = (q: string) => (typeof matchMedia === "function" ? matchMedia(q).matches : false);

/** What the screen is: compact (a phone: fewer, smaller panels), narrow (the top bar's buttons go in a menu) and
 *  touch (drive with a stick, not keys). */
export function useLayout(): { compact: boolean; narrow: boolean; touch: boolean } {
  const [now, setNow] = useState(() => ({ compact: query(COMPACT), narrow: query(NARROW), touch: query(TOUCH) }));
  useEffect(() => {
    if (typeof matchMedia !== "function") return;
    const lists = [matchMedia(COMPACT), matchMedia(NARROW), matchMedia(TOUCH)];
    const update = () => setNow({ compact: lists[0]!.matches, narrow: lists[1]!.matches, touch: lists[2]!.matches });
    lists.forEach((l) => l.addEventListener("change", update));
    return () => lists.forEach((l) => l.removeEventListener("change", update));
  }, []);
  return now;
}
