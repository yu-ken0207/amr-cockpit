import { PHONE_FAILED, signInFromLink } from "./features/phone/signIn";

// A phone link signs in before the page connects to the server (state/robot.tsx does on loading), so it opens signed in.
void signInFromLink().then((ok) => {
  if (ok === false) sessionStorage.setItem(PHONE_FAILED, "1");
  void import("./mount");
});
