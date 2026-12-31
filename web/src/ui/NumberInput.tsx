import { useEffect, useState, type CSSProperties } from "react";
import { within } from "../features/settings/settings";

interface Props {
  value: number | null;
  /** Given when the box is left (or on Enter), kept within lo..hi on that step. */
  onSave: (v: number) => void;
  /** The box may be left empty: this is what that means. Without it the stored number comes back. */
  onEmpty?: () => void;
  lo: number;
  hi: number;
  step: number;
  label: string;
  placeholder?: string;
  className?: string;
  style?: CSSProperties;
}

/** A number box that lets a number be typed: "0.3" goes through "0", and "80" through "8", which may both be out of range,
 *  so what is typed counts once it is finished, not on every key. */
export function NumberInput({ value, onSave, onEmpty, lo, hi, step, label, placeholder, className = "field", style }: Props) {
  const stored = value == null ? "" : String(value);
  const [text, setText] = useState(stored);
  useEffect(() => setText(stored), [stored]);
  const done = () => {
    if (text === stored) return;
    if (text.trim() === "" && onEmpty) { onEmpty(); return; }
    const v = within(text, lo, hi, step);
    if (v == null || v === value) { setText(stored); return; }
    setText(String(v));
    onSave(v);
  };
  return <input className={className} style={style} type="number" inputMode="decimal" min={lo} max={hi} step={step} value={text}
    aria-label={label} placeholder={placeholder} onChange={(e) => setText(e.target.value)} onBlur={done}
    onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />;
}
