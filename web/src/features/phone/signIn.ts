import { api } from "../../api/rest";

// Kept apart from the rest of the page: it runs before anything connects to the server.

export const PHONE_FAILED = "amr_cockpit_phone_failed"; // the link did not sign in: the sign-in page says why

/** Opened from a phone link: signs in with its code and takes it out of the address. False when it did not work. */
export async function signInFromLink(): Promise<boolean | null> {
  const url = new URL(location.href);
  const code = url.searchParams.get("phone");
  if (!code) return null;
  url.searchParams.delete("phone");
  history.replaceState(null, "", url.pathname + url.search + url.hash);
  return (await api.loginPhone(code)).saved !== null;
}
