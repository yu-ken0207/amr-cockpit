/** An icon by its path (@mdi/js), in the colour of the text around it. */
export function Icon({ path, size = 24 }: { path: string; size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden style={{ flex: "none", display: "block" }}><path d={path} /></svg>;
}

/** An icon on a soft square: what a card or a line is about. */
export function IconBox({ path, tone = "" }: { path: string; tone?: "" | "on" | "ok" | "bad" }) {
  return <span className={`iconBox ${tone}`}><Icon path={path} /></span>;
}
