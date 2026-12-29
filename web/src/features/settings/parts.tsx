import { useEffect, useState, type ReactNode } from "react";
import { useI18n } from "../../i18n";
import { Hint } from "../../ui/Hint";
import { within } from "./settings";
import p from "../patrol/patrol.module.css";
import s from "./settings.module.css";

// The pieces settings pages are made of: cards of lines, each with what it is and its control.

export function Card({ children }: { children: ReactNode }) {
  return <div className={s.card}>{children}</div>;
}

/** One line of a card: what it is (and a word on it, with more behind "?"), then its control. */
export function Item({ label, hint, more, children, stack, onLabel }: { label: string; hint?: string; more?: string; children?: ReactNode; stack?: boolean;
  onLabel?: () => void }) {
  return (
    <div className={`${s.item} ${stack ? s.stack : ""}`}>
      <div className={`${s.label} ${onLabel ? s.pressable : ""}`} onClick={onLabel}>
        <div>{label}</div>{hint && (more ? <Hint className={s.hint} more={more}>{hint}</Hint> : <div className={s.hint}>{hint}</div>)}
      </div>
      {children}
    </div>
  );
}

export function Switch({ on, label, onChange, disabled }: { on: boolean; label: string; onChange: (on: boolean) => void; disabled?: boolean }) {
  return <button className={`${p.switch} ${on ? p.on : ""}`} aria-pressed={on} aria-label={label} disabled={disabled}
    onClick={() => onChange(!on)} />;
}

/** A line with a switch: the words switch it too, as on a phone. */
export function Toggle({ label, hint, more, on, onChange }: { label: string; hint?: string; more?: string; on: boolean; onChange: (on: boolean) => void }) {
  return (
    <Item label={label} hint={hint} more={more} onLabel={() => onChange(!on)}>
      <Switch on={on} label={label} onChange={onChange} />
    </Item>
  );
}

/** A text box saved when it is left (or on Enter), not on every key. */
export function TextField({ value, onSave, ...rest }: { value: string; onSave: (v: string) => void; placeholder?: string;
  maxLength?: number; disabled?: boolean; label: string }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  const done = () => { if (text !== value) onSave(text); };
  return <input className={`field ${s.text}`} value={text} aria-label={rest.label} placeholder={rest.placeholder}
    maxLength={rest.maxLength} disabled={rest.disabled} onChange={(e) => setText(e.target.value)} onBlur={done}
    onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />;
}

/** A number saved when it is left, kept within lo..hi on that step; anything else puts the stored one back. */
export function NumberField({ value, onSave, lo, hi, step, unit, label }: { value: number; onSave: (v: number) => void; lo: number;
  hi: number; step: number; unit?: string; label: string }) {
  const { t } = useI18n();
  const [text, setText] = useState(String(value));
  const [beyond, setBeyond] = useState(false); // what was typed was out of its range, and another number was kept
  useEffect(() => setText(String(value)), [value]);
  const done = () => {
    const v = within(text, lo, hi, step);
    setBeyond(text.trim() !== "" && (Number(text) < lo || Number(text) > hi));
    if (v == null || v === value) { setText(String(value)); return; }
    setText(String(v)); onSave(v);
  };
  return (
    <span className={s.number}>
      <input className="field" type="number" inputMode="decimal" min={lo} max={hi} step={step} value={text} aria-label={label}
        onChange={(e) => { setText(e.target.value); setBeyond(false); }} onBlur={done}
        onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />
      {beyond && <span className={s.unit} role="alert">{t("settings.range", { lo, hi })}</span>}
      {unit && <span className={s.unit}>{unit}</span>}
    </span>
  );
}
