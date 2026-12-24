import { useCallback, useEffect, useMemo, useRef, useState, type MutableRefObject } from "react";
import { useI18n } from "../../i18n";
import { useCaps, useLink, useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { fetchStill, openFrames, openWebRTC, robotTurns, videoStats, type Frame } from "./frames";
import { useTransport } from "./transport";

const LOOK_MS = 60_000; // how long a look at a resting robot's camera is live

/** Each camera's latest frame, by its id. */
export type CameraFrames = MutableRefObject<Record<string, Frame>>;

export interface Cameras {
  frames: CameraFrames;
  /** Cameras that show their last picture instead of a stream, and when it was taken (null: there is none). */
  still: Record<string, number | null>;
  /** Show these live for a minute, though the robot rests. */
  look: (ids: string[]) => void;
}

/** Both cameras' pictures, for whatever shows them (the driving view, the home screen): they go on as the page changes.
 *  A robot at rest on its charger is not woken by an open page: streaming a camera that is not `quiet` would set its lidar turning. */
export function useCameraFrames(driving: boolean): Cameras {
  const caps = useCaps();
  const { state } = useRobot();
  const front = caps?.cameras.find((c) => c.role === "front")?.id;
  const back = caps?.cameras.find((c) => c.role === "back")?.id;
  const quiet = useMemo(() => new Set(caps?.cameras.filter((c) => c.quiet).map((c) => c.id)), [caps]); // these wake nothing
  const frames = useRef<Record<string, Frame>>({});
  const [until, setUntil] = useState<Record<string, number>>({});
  const look = useCallback((ids: string[]) => setUntil((u) => ({ ...u, ...Object.fromEntries(ids.map((id) => [id, Date.now() + LOOK_MS])) })), []);
  const known = !!state; // nothing is streamed before it has said whether it rests
  const rests = !!state?.at_rest;

  useEffect(() => { // opening the driving view is a look too
    if (driving && rests) look([front, back].filter((id): id is string => !!id));
  }, [driving, rests, front, back, look]);
  useEffect(() => {
    const next = Math.min(...Object.values(until));
    if (!Number.isFinite(next)) return;
    const timer = setTimeout(() => setUntil((u) => Object.fromEntries(Object.entries(u).filter(([, at]) => at > Date.now()))), Math.max(0, next - Date.now()) + 50);
    return () => clearTimeout(timer);
  }, [until]);

  const shows = (id: string | undefined) => (!id || !known ? "nothing" : !rests || quiet.has(id) || until[id] ? "live" : "still");
  const frontTaken = useCamera(frames, front, shows(front));
  const backTaken = useCamera(frames, back, shows(back));
  const frontStill = shows(front) === "still", backStill = shows(back) === "still";
  const still = useMemo(() => ({
    ...(front && frontStill ? { [front]: frontTaken } : {}), ...(back && backStill ? { [back]: backTaken } : {}),
  }), [front, back, frontStill, backStill, frontTaken, backTaken]);

  // The robot's turn, from every state message (renders can skip one).
  const link = useLink();
  useEffect(() => {
    let last: unknown = null;
    return link.subscribe(() => {
      const s = link.snapshot.state;
      if (s && s !== last) {
        last = s;
        robotTurns.add(s.at, s.odom?.w ?? 0, performance.now());
      }
    });
  }, [link]);

  return useMemo(() => ({ frames, still, look }), [still, look]);
}

/** One camera into `frames`: its stream, or its last picture; when that one was taken. */
function useCamera(frames: CameraFrames, id: string | undefined, shows: "nothing" | "live" | "still"): number | null {
  const link = useLink();
  const toast = useToast();
  const { t } = useI18n();
  const { hello } = useRobot();
  const [streamKey, setStreamKey] = useState(Date.now());
  const [taken, setTaken] = useState<number | null>(null);
  const webrtc = useTransport() === "webrtc" && !!hello?.webrtc;
  const iceKey = JSON.stringify(hello?.ice_servers ?? []);
  useEffect(() => link.onOpen(() => setStreamKey(Date.now())), [link]);

  // Over WebRTC when this browser asked for it and the server has it; MJPEG otherwise, or when WebRTC fails.
  useEffect(() => {
    if (!id || shows !== "live") return;
    const got = frames.current;
    const stops: (() => void)[] = [];
    const keep = (f: Frame) => { got[id]?.bitmap.close(); got[id] = f; videoStats.note(id, f.taken, performance.now()); };
    const seen = (stream: string, n: number) => link.send({ t: "frames_seen", stream, n });
    const mjpeg = () => stops.push(openFrames(`stream/${id}/frames?${streamKey}`, keep, seen));
    if (webrtc) {
      const ice = (JSON.parse(iceKey) as { urls: string[]; username?: string | null; credential?: string | null }[])
        .map(({ urls, username, credential }) => ({ urls, ...(username ? { username } : {}), ...(credential ? { credential } : {}) }));
      // a video frame does not say when it was taken: when it arrived, less how old frames reach the server
      const takenOf = (arrived: number) => robotTurns.serverTime(arrived) - (link.snapshot.state?.frame_ms[id] ?? 0) / 1000;
      stops.push(openWebRTC(`api/webrtc/${id}`, keep, takenOf, () => {
        toast(t("video.webrtcFailed"));
        mjpeg();
      }, ice));
    } else mjpeg();
    return () => {
      stops.forEach((stop) => stop());
      got[id]?.bitmap.close();
      delete got[id];
      videoStats.forget(id);
    };
  }, [frames, id, shows, streamKey, webrtc, link, toast, t, iceKey]);

  useEffect(() => {
    if (!id || shows !== "still") return;
    const got = frames.current;
    let gone = false;
    setTaken(null);
    void fetchStill(`stream/${id}/still`).then((f) => {
      if (!f) return;
      if (gone) { f.bitmap.close(); return; }
      got[id]?.bitmap.close();
      got[id] = f;
      setTaken(f.taken);
    });
    return () => { gone = true; }; // the picture stays until the stream's first frame
  }, [frames, id, shows, streamKey]);
  return taken;
}
