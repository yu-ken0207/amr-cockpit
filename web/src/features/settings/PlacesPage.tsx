import { useEffect, useState } from "react";
import type { PlaceNotes } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useToast } from "../../ui/Toast";
import { Card, Item, TextField } from "./parts";
import s from "./settings.module.css";

/** Settings › Places: a line on each saved place, which the assistant's models are given (docs/assistant.md). */
export function PlacesPage() {
  const { t } = useI18n();
  const toast = useToast();
  const [doc, setDoc] = useState<PlaceNotes | null>(null);
  useEffect(() => { void api.placeNotes().then(setDoc); }, []);
  if (!doc) return null;

  const save = async (id: string, note: string) => {
    const next = { places: doc.places.map((p) => (p.id === id ? { ...p, note } : p)) };
    setDoc(next);
    const { saved, detail } = await api.savePlaceNotes(next);
    if (saved) { setDoc(saved); toast(t("patrol.set.saved")); } else toast(t("patrol.set.saveFail", { detail }), true);
  };

  return (
    <>
      <p className={s.foot}>{t("places.intro")}</p>
      {doc.places.length === 0 ? <p className={s.foot}>{t("places.none")}</p> : (
        <Card>
          {doc.places.map((p) => (
            <Item key={p.id} label={p.name} stack>
              <TextField label={p.name} value={p.note} maxLength={200} placeholder={t("places.placeholder")} onSave={(v) => void save(p.id, v)} />
            </Item>
          ))}
        </Card>
      )}
    </>
  );
}
