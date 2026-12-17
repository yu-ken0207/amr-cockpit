import { api } from "./api/rest";
import { PHONE_FAILED, signInFromLink } from "./features/phone/signIn";

// A phone link signs in before the page connects to the server (state/robot.tsx does on loading), so it opens signed in.
// With several robots the cockpit's own address is the page of all of them, which connects to none.
void signInFromLink().then(async (ok) => {
  if (ok === false) sessionStorage.setItem(PHONE_FAILED, "1");
  const session = await api.session();
  void (session?.fleet_page ? import("./features/fleet/mount") : import("./mount"));
});
