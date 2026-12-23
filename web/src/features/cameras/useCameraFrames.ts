import { useEffect, useRef, useState, type MutableRefObject } from "react";
import { useI18n } from "../../i18n";
import { useCaps, useLink, useRobot } from "../../state/robot";
import { useToast } from "../../ui/Toast";
import { openFrames, openWebRTC, robotTurns, videoStats, type Frame } from "./frames";
import { useTransport } from "./transport";

/** Each camera's latest frame, by its id. */
export type CameraFrames = MutableRefObject<Record<string, Frame>>;

/** Both cameras' streams, for whatever shows them (the driving view, the home screen): they go on as the page changes. */
export function useCameraFrames(): CameraFrames {
  const link = useLink();
  const toast = useToast();
  const { t } = useI18n();
  const { hello } = useRobot();
  const caps = useCaps();
  const frames = useRef<Record<string, Frame>>({});
  const [streamKey, setStreamKey] = useState(Date.now());
  const transport = useTransport();
  const webrtc = transport === "webrtc" && !!hello?.webrtc;
  const iceKey = JSON.stringify(hello?.ice_servers ?? []);
  const front = caps?.cameras.find((c) => c.role === "front");
  const back = caps?.cameras.find((c) => c.role === "back");

  useEffect(() => link.onOpen(() => setStreamKey(Date.now())), [link]);

  // Both cameras stream all the time, so reversing swaps them at once; each keeps its latest frame.
  const ids = [front?.id, back?.id].filter((id): id is string => !!id).join(" ");
  // Over WebRTC when this browser asked for it and the server has it; MJPEG otherwise, or when WebRTC fails.
  useEffect(() => {
    if (!ids) return;
    const got = frames.current;
    const stops: (() => void)[] = [];
    const ice = (JSON.parse(iceKey) as { urls: string[]; username?: string | null; credential?: string | null }[])
      .map(({ urls, username, credential }) => ({ urls, ...(username ? { username } : {}), ...(credential ? { credential } : {}) }));
    for (const id of ids.split(" ")) {
      const keep = (f: Frame) => { got[id]?.bitmap.close(); got[id] = f; videoStats.note(id, f.taken, performance.now()); };
      const seen = (stream: string, n: number) => link.send({ t: "frames_seen", stream, n });
      const mjpeg = () => stops.push(openFrames(`stream/${id}/frames?${streamKey}`, keep, seen));
      if (!webrtc) { mjpeg(); continue; }
      // a video frame does not say when it was taken: when it arrived, less how old frames reach the server
      const takenOf = (arrived: number) => robotTurns.serverTime(arrived) - (link.snapshot.state?.frame_ms[id] ?? 0) / 1000;
      stops.push(openWebRTC(`api/webrtc/${id}`, keep, takenOf, () => {
        toast(t("video.webrtcFailed"));
        mjpeg();
      }, ice));
    }
    return () => {
      stops.forEach((stop) => stop());
      for (const id of Object.keys(got)) { got[id]!.bitmap.close(); delete got[id]; videoStats.forget(id); }
    };
  }, [ids, streamKey, webrtc, link, toast, t, iceKey]);

  // The robot's turn, from every state message (renders can skip one).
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

  return frames;
}
