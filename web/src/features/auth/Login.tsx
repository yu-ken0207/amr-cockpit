import { useLink } from "../../state/robot";
import { SignIn } from "./SignIn";

/** A robot's sign-in screen: once signed in, its page connects again. */
export function Login({ onCancel }: { onCancel?: () => void }) {
  const link = useLink();
  return <SignIn onCancel={onCancel} onSignedIn={() => { link.reconnect(); onCancel?.(); }} />;
}
