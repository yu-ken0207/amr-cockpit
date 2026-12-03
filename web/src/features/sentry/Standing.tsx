import type { SentryEvent } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useToast } from "../../ui/Toast";

/** What a sentry event is called: somebody lying down perhaps apart from somebody lying down. */
export function useEventName() {
  const { t } = useI18n();
  return (ev: SentryEvent) => (ev.unsure ? t("sentry.kind.person_down_unsure") : t(`sentry.kind.${ev.kind}`));
}

/** "A thing standing there", for somebody the sentry told about: one press and the place is not told again; it can
 *  be taken back (docs/sentry.md). Nothing for other events, or one with no place on the map. */
export function StandingButton({ session, ev, onChange }: { session: string; ev: SentryEvent; onChange: (ev: SentryEvent) => void }) {
  const { t } = useI18n();
  const toast = useToast();
  if (ev.kind !== "person" || ev.x == null || ev.y == null) return null;
  const set = async (on: boolean) => {
    const got = await api.sentryStanding(session, ev.id, on);
    if (!got) { toast(t("sentry.standing.failed"), true); return; }
    onChange(got);
    if (on) toast(t("sentry.standing.done"), false, { label: t("toast.undo"), run: () => void set(false) });
  };
  return ev.standing ? (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 8, fontSize: 12.5 }}>
      {t("sentry.standing.marked")}
      <button className="btn" onClick={() => void set(false)}>{t("sentry.standing.forget")}</button>
    </span>
  ) : (
    <button className="btn" title={t("sentry.standing.hint")} onClick={() => void set(true)}>{t("sentry.standing.mark")}</button>
  );
}
