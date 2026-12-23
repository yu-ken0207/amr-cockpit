/** When something is due, short: the time today, "tomorrow 09:00", or the day and time. */
export function whenShort(at: number, tomorrow: string, lang: string, now = new Date()): string {
  const d = new Date(at * 1000);
  const hm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  const midnight = (x: Date, plus = 0) => +new Date(x.getFullYear(), x.getMonth(), x.getDate() + plus);
  if (midnight(d) === midnight(now)) return hm;
  if (midnight(d) === midnight(now, 1)) return `${tomorrow} ${hm}`;
  return `${d.toLocaleDateString(lang, { month: "numeric", day: "numeric" })} ${hm}`;
}
