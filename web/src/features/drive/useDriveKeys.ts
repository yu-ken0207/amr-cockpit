import { useCallback, useEffect, useRef, useState } from "react";
import type { DriveKeys } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { useCaps, useLink, useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { firstPad, moved, readPad } from "./pad";
import { DEAD, pushed } from "./stick";

const KEYMAP: Record<string, keyof DriveKeys> = {
  w: "up", arrowup: "up", s: "down", arrowdown: "down",
  a: "left", arrowleft: "left", d: "right", arrowright: "right",
};
const NONE: DriveKeys = { up: false, down: false, left: false, right: false };
const FULL = { v: 1, w: 1 }; // keys push all the way
const SLOW_V = 0.07;
const SLOW_W = 0.3;
const PREFS_KEY = "amr_cockpit_drive";
// a gamepad at rest; engaged: it took control and drives; refused: someone else drives, until LB is let go
const IDLE_PAD = { held: false, slow: false, stop: false, stick: [0, 0] as [number, number], engaged: false, refused: false };

export interface DriveControls {
  keys: DriveKeys;
  /** Take control (or say who has it) and stop navigation: what any drive input does first. */
  startDriving: () => boolean;
  /** A touch stick at (x, y), each -1..1 with y forward; null when let go. */
  setStick: (p: [number, number] | null) => void;
  /** Stop: what Space does. */
  stop: () => void;
  /** An on-screen key held down or let go (by mouse): as the keyboard's, taking control first. */
  press: (key: keyof DriveKeys, down: boolean) => void;
  /** The on-screen slow key: on until clicked again (Shift is held instead). */
  toggleSlow: () => void;
  /** The on-screen stop key: what Space does (stops what this page drives, else the emergency stop). */
  brake: () => void;
  slow: boolean;
  braking: boolean;
  maxV: number;
  maxW: number;
  setMaxV: (v: number) => void;
  setMaxW: (w: number) => void;
  /** A gamepad is connected (pad.ts): hold LB to drive. */
  pad: boolean;
}

function loadPrefs(): { maxV: number; maxW: number } {
  try {
    const p = JSON.parse(localStorage.getItem(PREFS_KEY) ?? "{}") as { maxV?: number; maxW?: number };
    return { maxV: p.maxV ?? 0.2, maxW: p.maxW ?? 0.4 };
  } catch {
    return { maxV: 0.2, maxW: 0.4 };
  }
}

/**
 * Keyboard driving. Keys are re-sent every 0.1 s; the server treats 0.3 s of silence as "released".
 * Disabled while the map or a text field has focus. Top speed and steering are remembered per browser.
 * A gamepad drives too, while LB is held (pad.ts): it takes control once a stick is pushed, and letting go of LB,
 * pulling the gamepad out or switching away stops it, like letting go of the keys.
 */
export function useDriveKeys(enabled: boolean): DriveControls {
  const link = useLink();
  const toast = useToast();
  const { t } = useI18n();
  const caps = useCaps();
  const { isOwner, mayRun } = useRobot();
  const [keys, setKeys] = useState<DriveKeys>(NONE);
  const amount = useRef(FULL);
  const [slow, setSlow] = useState(false);
  const [braking, setBraking] = useState(false);
  const [prefs, setPrefs] = useState(loadPrefs);
  const keysRef = useRef(keys);
  keysRef.current = keys;
  const prefsRef = useRef(prefs);
  prefsRef.current = prefs;
  const [pad, setPad] = useState(() => !!firstPad());
  const padWas = useRef(IDLE_PAD);

  const limits = useCallback((p: { maxV: number; maxW: number }, isSlow: boolean) => ({
    v: isSlow ? Math.min(SLOW_V, p.maxV) : Math.min(p.maxV, caps?.max_linear ?? p.maxV),
    w: isSlow ? Math.min(SLOW_W, p.maxW) : Math.min(p.maxW, caps?.max_angular ?? p.maxW),
  }), [caps]);

  const sendSpeed = useCallback((p: { maxV: number; maxW: number }, isSlow: boolean) => {
    link.send({ t: "speed", ...limits(p, isSlow) });
  }, [link, limits]);

  const update = (next: { maxV: number; maxW: number }) => {
    setPrefs(next);
    try { localStorage.setItem(PREFS_KEY, JSON.stringify(next)); } catch { /* storage blocked */ }
    if (!slow) sendSpeed(next, false);
  };

  // A new controller starts with the server's defaults: push our own settings when we get control.
  useEffect(() => { if (isOwner) sendSpeed(prefs, slow); }, [isOwner]); // only when control changes hands

  const pushKeys = useCallback((next: DriveKeys, how = FULL) => {
    setKeys(next);
    keysRef.current = next;
    amount.current = how;
    if (link.isOwner) link.send({ t: "keys", ...next, ...how });
  }, [link]);

  const startDriving = useCallback(() => {
    const s = link.snapshot.state;
    if (s && !s.teleop.owner) link.send({ t: "take" });
    else if (s && !link.isOwner) { toast(t("toast.someoneElse"), true); return false; }
    if (s?.status?.command || s?.route) link.send({ t: "cancel" }); // a drive input takes over from navigation
    return true;
  }, [link, toast, t]);

  const setStick = useCallback((p: [number, number] | null) => {
    if (!p) { pushKeys(NONE); return; }
    const [x, y] = p;
    pushKeys({ up: y > DEAD, down: y < -DEAD, left: x < -DEAD, right: x > DEAD }, { v: pushed(y), w: pushed(x) });
  }, [pushKeys]);

  const stop = useCallback(() => {
    pushKeys(NONE);
    const s = link.snapshot.state;
    if (!link.isOwner || !s) return;
    if (s.teleop.retrace.active) link.send({ t: "cancel_retrace" });
    link.send({ t: "cancel" }); // also with no command on its way: a way may be being worked out, or it stands between two
  }, [link, pushKeys]);

  const brake = useCallback(() => {
    if (link.isOwner && link.snapshot.connected) stop();
    else if (!link.snapshot.state?.estop) toast(t(link.snapshot.connected && link.send({ t: "estop" }) ? "estop.pressed" : "estop.notSent"), true);
  }, [link, stop, toast, t]);

  const press = useCallback((key: keyof DriveKeys, down: boolean) => {
    if (down && !startDriving()) return;
    pushKeys({ ...keysRef.current, [key]: down });
  }, [pushKeys, startDriving]);

  const releaseAll = useCallback(() => {
    pushKeys(NONE);
    setSlow((s) => { if (s) sendSpeed(prefs, false); return false; });
  }, [pushKeys, sendSpeed, prefs]);

  useEffect(() => {
    const id = setInterval(() => { if (link.isOwner) link.send({ t: "keys", ...keysRef.current, ...amount.current }); }, 100);
    return () => clearInterval(id);
  }, [link]);

  useEffect(() => {
    if (!enabled) { releaseAll(); return; }
    const down = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input, select, textarea")) return;
      const key = e.key.toLowerCase();
      if (e.code === "Space") {
        e.preventDefault();
        setBraking(true);
        brake();
        return;
      }
      if (key === "shift") { setSlow((s) => { if (!s) sendSpeed(prefs, true); return true; }); return; }
      const k = KEYMAP[key];
      if (!k) return;
      e.preventDefault();
      if (e.repeat || !startDriving()) return;
      pushKeys({ ...keysRef.current, [k]: true });
    };
    const up = (e: KeyboardEvent) => {
      const key = e.key.toLowerCase();
      if (e.code === "Space") { setBraking(false); return; }
      if (key === "shift") { setSlow(false); sendSpeed(prefs, false); return; }
      const k = KEYMAP[key];
      if (k) pushKeys({ ...keysRef.current, [k]: false });
    };
    const hidden = () => { if (document.hidden) releaseAll(); };
    addEventListener("keydown", down);
    addEventListener("keyup", up);
    addEventListener("blur", releaseAll);
    document.addEventListener("visibilitychange", hidden);
    return () => {
      removeEventListener("keydown", down);
      removeEventListener("keyup", up);
      removeEventListener("blur", releaseAll);
      document.removeEventListener("visibilitychange", hidden);
    };
  }, [enabled, pushKeys, releaseAll, sendSpeed, prefs, startDriving, brake]);

  // the gamepad: said when it comes and goes; what it holds read twenty times a second while this page may drive
  useEffect(() => {
    const on = () => { setPad(true); if (mayRun) toast(t("pad.on")); };
    const off = () => {
      setPad(!!firstPad());
      if (padWas.current.engaged) { setStick(null); toast(t("pad.off"), true); }
      padWas.current = IDLE_PAD;
    };
    addEventListener("gamepadconnected", on);
    addEventListener("gamepaddisconnected", off);
    return () => { removeEventListener("gamepadconnected", on); removeEventListener("gamepaddisconnected", off); };
  }, [setStick, toast, t, mayRun]);

  useEffect(() => {
    if (!enabled || !pad) return;
    const id = setInterval(() => {
      const g = firstPad();
      if (!g) return;
      const was = padWas.current, now = readPad(g);
      if (now.stop && !was.stop) { setBraking(true); brake(); }
      if (!now.stop && was.stop) setBraking(false);
      if (now.slow !== was.slow) { setSlow(now.slow); sendSpeed(prefsRef.current, now.slow); }
      let { engaged, refused } = was;
      if (!now.held) {
        if (engaged) setStick(null);
        engaged = refused = false;
      } else if (!engaged && !refused && Math.hypot(...now.stick) > DEAD) {
        engaged = startDriving();
        refused = !engaged;
        if (engaged) setStick(now.stick);
      } else if (engaged && moved(now.stick, was.stick)) {
        setStick(now.stick);
      }
      padWas.current = { ...now, engaged, refused };
    }, 50);
    return () => {
      clearInterval(id);
      if (padWas.current.engaged) setStick(null);
      if (padWas.current.slow) { setSlow(false); sendSpeed(prefsRef.current, false); }
      padWas.current = IDLE_PAD;
    };
  }, [enabled, pad, brake, sendSpeed, setStick, startDriving]); // eslint-disable-line react-hooks/exhaustive-deps

  return {
    pad, keys, slow, braking, maxV: prefs.maxV, maxW: prefs.maxW, startDriving, setStick, stop, press, brake,
    toggleSlow: () => setSlow((on) => { sendSpeed(prefs, !on); return !on; }),
    setMaxV: (v) => update({ ...prefs, maxV: v }),
    setMaxW: (w) => update({ ...prefs, maxW: w }),
  };
}
