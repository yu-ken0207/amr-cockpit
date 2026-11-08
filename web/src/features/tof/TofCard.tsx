import { useEffect, useRef } from "react";
import { useI18n } from "../../i18n";
import { isCharging, useLink, useRobot } from "../../state/robot";
import styles from "./tof.module.css";

const MAX_MM = 3000;

/** Depth image: near red, far blue, 0-3 m, black where there is no reading.
 *  The server sends width and height (2 bytes each) followed by 16-bit depth in mm. */
export function TofCard() {
  const { t } = useI18n();
  const link = useLink();
  const { state } = useRobot();
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const on = () => link.send({ t: "tof", on: true });
    on();
    const offOpen = link.onOpen(on);
    const offTof = link.onTof((buf) => {
      const c = canvas.current, g = c?.getContext("2d");
      if (!c || !g) return;
      const dv = new DataView(buf), w = dv.getUint16(0, true), h = dv.getUint16(2, true);
      const depth = new Uint16Array(buf.slice(4));
      if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
      const img = g.createImageData(w, h);
      for (let i = 0; i < w * h; i++) {
        const d = depth[i] ?? 0, k = Math.min(d / MAX_MM, 1);
        img.data.set(d ? [255 * (1 - k), 60, 255 * k, 255] : [0, 0, 0, 255], i * 4);
      }
      g.putImageData(img, 0, 0);
    });
    return () => { offOpen(); offTof(); link.send({ t: "tof", on: false }); };
  }, [link]);

  const fps = state?.fps.tof ?? 0;
  const status = fps ? `${fps} fps` : isCharging(state?.status?.power) ? t("tof.onDock") : t("tof.waiting");
  return (
    <div className={`glass ${styles.card}`}>
      <div className={styles.title}><span>{t("tof.title")}</span><span className="num">{status}</span></div>
      <canvas ref={canvas} width={160} height={120} />
    </div>
  );
}
