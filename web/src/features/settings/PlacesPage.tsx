import { useEffect, useState } from "react";
import type { PlaceNotes } from "../../api/protocol";
import { api } from "../../api/rest";
import { useI18n } from "../../i18n";
import { useToast } from "../../ui/Toast";
import { Card, Item, TextField } from "./parts";
import s from "./settings.module.css";
import { Hint } from "../../ui/Hint";

/** Settings › Places: a line on each saved place, which the assistant's models are given (docs/assistant.md). */
export function PlacesPage() {
  const { t } = useI18n();
  const toast = useToast();
  const [doc, setDoc] = useState<PlaceNotes | null>(null);
  const [name, setName] = useState("");
  const [removing, setRemoving] = useState<string | null>(null);
  useEffect(() => { void api.placeNotes().then(setDoc); }, []);
  if (!doc) return null;

  const save = async (id: string, note: string) => {
    const next = { places: doc.places.map((p) => (p.id === id ? { ...p, note } : p)) };
    setDoc(next);
    const { saved, detail } = await api.savePlaceNotes(next);
    if (saved) { setDoc(saved); toast(t("patrol.set.saved")); } else toast(t("patrol.set.saveFail", { detail }), true);
  };

  const taken = ({ saved, detail }: { saved: PlaceNotes | null; detail: string }, said: string) => {
    if (saved) { setDoc(saved); toast(said); return true; }
    toast(detail === "name_taken" ? t("places.nameTaken") : detail === "in_wall" ? t("places.inWall") : t("patrol.set.saveFail", { detail }), true);
    return false;
  };

  return (
    <>
      <Hint className={s.foot} more={t("places.intro.more")}>{t("places.intro")}</Hint>
      {doc.places.length === 0 ? <p className={s.foot}>{t("places.none")}</p> : (
        <Card>
          {doc.places.map((p) => (
            <Item key={p.id} label={p.name} stack>
              {p.own && (
                <button className={`btn ${removing === p.id ? "danger" : ""}`} onBlur={() => setRemoving(null)}
                  onClick={async () => { if (removing === p.id) taken(await api.removePlace(p.id), t("orders.gone")); else setRemoving(p.id); }}>
                  {t(removing === p.id ? "patrol.set.removeSure" : "patrol.set.remove")}
                </button>
              )}
              <TextField label={p.name} value={p.note} maxLength={200} placeholder={t("places.placeholder")} onSave={(v) => void save(p.id, v)} />
            </Item>
          ))}
        </Card>
      )}
      <Card>
        <Item label={t("places.here")} hint={t("places.hereHint")} more={t("places.hereHint.more")} stack>
          <form className={s.inline} onSubmit={async (e) => { e.preventDefault(); if (taken(await api.addPlace(name.trim()), t("patrol.set.saved"))) setName(""); }}>
            <input className={`field ${s.text}`} value={name} maxLength={40} aria-label={t("places.name")} placeholder={t("places.name")}
              onChange={(e) => setName(e.target.value)} />
            <button className="btn" type="submit" disabled={!name.trim()}>{t("places.add")}</button>
          </form>
        </Item>
      </Card>
    </>
  );
}
