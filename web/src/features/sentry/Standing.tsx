import type { SentryEvent } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useToast } from "../../ui/Toast";

/** What a sentry event is called: somebody lying down perhaps apart from somebody lying down, and a false alarm seen again. */
export function useEventName() {
  const { t } = useI18n();
  return (ev: SentryEvent) => (ev.unsure ? t("sentry.kind.person_down_unsure") : ev.kind === "smoke" && ev.standing ? t("sentry.kind.smoke_same") : t(`sentry.kind.${ev.kind}`));
}

/** "A thing standing there", for somebody the sentry told about: one press and somebody there is not told again,
 *  and somebody lying down there is told without the mention and not guarded; it can be taken back (docs/sentry.md).
 *  Nothing for smoke, or an event with no place on the map. */
export function StandingButton({ session, ev, onChange }: { session: string; ev: SentryEvent; onChange: (ev: SentryEvent) => void }) {
  const { t } = useI18n();
  const toast = useToast();
  if (ev.kind === "smoke" || ev.x == null || ev.y == null) return null;
  const down = ev.kind === "person_down";
  const set = async (on: boolean) => {
    const got = await api.sentryStanding(session, ev.id, on);
    if (!got) { toast(t("sentry.standing.failed"), true); return; }
    onChange(got);
    if (on) toast(t(down ? "sentry.standing.doneDown" : "sentry.standing.done"), false, { label: t("toast.undo"), run: () => void set(false) });
  };
  return ev.standing ? (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 8, fontSize: 14.5 }}>
      {t("sentry.standing.marked")}
      <button className="btn" onClick={() => void set(false)}>{t("sentry.standing.forget")}</button>
    </span>
  ) : (
    <button className="btn" title={t(down ? "sentry.standing.hintDown" : "sentry.standing.hint")} onClick={() => void set(true)}>{t("sentry.standing.mark")}</button>
  );
}
