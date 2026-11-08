import { useCallback, useEffect, useRef, useState } from "react";
import type { DriveKeys } from "../../api/protocol";
import { useI18n } from "../../i18n";
import { useCaps, useLink, useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";

const KEYMAP: Record<string, keyof DriveKeys> = {
  w: "up", arrowup: "up", s: "down", arrowdown: "down",
  a: "left", arrowleft: "left", d: "right", arrowright: "right",
};
const NONE: DriveKeys = { up: false, down: false, left: false, right: false };
const SLOW_V = 0.07;
const SLOW_W = 0.3;
const PREFS_KEY = "amr_cockpit_drive";

export interface DriveControls {
  keys: DriveKeys;
  slow: boolean;
  braking: boolean;
  maxV: number;
  maxW: number;
  setMaxV: (v: number) => void;
  setMaxW: (w: number) => void;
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
 */
export function useDriveKeys(enabled: boolean): DriveControls {
  const link = useLink();
  const toast = useToast();
  const { t } = useI18n();
  const caps = useCaps();
  const { isOwner } = useRobot();
  const [keys, setKeys] = useState<DriveKeys>(NONE);
  const [slow, setSlow] = useState(false);
  const [braking, setBraking] = useState(false);
  const [prefs, setPrefs] = useState(loadPrefs);
  const keysRef = useRef(keys);
  keysRef.current = keys;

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

  const pushKeys = useCallback((next: DriveKeys) => {
    setKeys(next);
    keysRef.current = next;
    if (link.isOwner) link.send({ t: "keys", ...next });
  }, [link]);

  const releaseAll = useCallback(() => {
    pushKeys(NONE);
    setSlow((s) => { if (s) sendSpeed(prefs, false); return false; });
  }, [pushKeys, sendSpeed, prefs]);

  useEffect(() => {
    const id = setInterval(() => { if (link.isOwner) link.send({ t: "keys", ...keysRef.current }); }, 100);
    return () => clearInterval(id);
  }, [link]);

  useEffect(() => {
    if (!enabled) { releaseAll(); return; }
    const stopAll = () => {
      pushKeys(NONE);
      const s = link.snapshot.state;
      if (!link.isOwner || !s) return;
      if (s.teleop.retrace.active) link.send({ t: "cancel_retrace" });
      if (s.status?.command) link.send({ t: "cancel" });
    };
    const down = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input, select, textarea")) return;
      const key = e.key.toLowerCase();
      if (e.code === "Space") {
        e.preventDefault();
        setBraking(true);
        if (link.isOwner) stopAll();
        else if (!link.snapshot.state?.estop) { link.send({ t: "estop" }); toast(t("estop.pressed"), true); }
        return;
      }
      if (key === "shift") { setSlow((s) => { if (!s) sendSpeed(prefs, true); return true; }); return; }
      const k = KEYMAP[key];
      if (!k) return;
      e.preventDefault();
      if (e.repeat) return;
      const s = link.snapshot.state;
      if (s && !s.teleop.owner) link.send({ t: "take" });
      else if (s && !link.isOwner) { toast(t("toast.someoneElse"), true); return; }
      if (s?.status?.command || s?.route) link.send({ t: "cancel" }); // a drive key takes over from navigation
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
  }, [enabled, link, toast, t, pushKeys, releaseAll, sendSpeed, prefs]);

  return {
    keys, slow, braking, maxV: prefs.maxV, maxW: prefs.maxW,
    setMaxV: (v) => update({ ...prefs, maxV: v }),
    setMaxW: (w) => update({ ...prefs, maxW: w }),
  };
}
