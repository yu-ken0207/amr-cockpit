# Accounts and roles

Three ways in, and they work together:

- **An account**: a name and a password, made in **Settings › Accounts**.
- **The access token** (`[auth] token` in the config file): whoever has it is an admin.
- **A trusted network** (`[auth] allow_networks`): no sign-in needed, when the cockpit is opened at an address or a name of its own ([Configuration](setup.md#configuration)).

Without any account everything works as before: trusted networks and the token can do everything.

## What each role may do

| | Viewer | Operator | Admin |
|---|---|---|---|
| Watch the cameras, map, records and photos | ✓ | ✓ | ✓ |
| Press the emergency stop, confirm a delivery | ✓ | ✓ | ✓ |
| Drive, go somewhere, release the emergency stop | | ✓ | ✓ |
| Keep a drive record past 30 days | | ✓ | ✓ |
| Delete a drive record | | | ✓ |
| Run and edit patrols, capture plans, the sentry, the guard and the other tasks | | ✓ | ✓ |
| Keep-out zones, moving a map, notifications and patrol settings | | | ✓ |
| Connect a robot, manage accounts | | | ✓ |

Everyone who can open the page may press the emergency stop: whoever sees something going wrong must be able to stop the robot. The server checks every request and every command; the page only hides what a role cannot do.

## Letting people watch, and having them sign in to drive

1. In **Settings › Accounts**, add an account for yourself with the role *Admin*, then one for each person.
2. Set **Trusted networks, not signed in** to *Viewer*.

People on the trusted networks now see the robot at once, and a **Sign in** button. While somebody with an account drives, the others see their name.

The same goes for programs on those networks: one that drives the robot or changes settings through the API needs an admin or operator session once the networks are set to *Viewer*. Agents that only review patrols ([agent API](patrol.md#agent-api)) are not affected; they go by `[agent] allow_networks`.

## Open on a phone

**Settings › Open on a phone** shows a QR code. Scan it with the phone's camera: the cockpit opens there signed in as whoever showed the code, with no password to type, and stays signed in for 30 days. Anyone already in can show one, a viewer too; the phone gets the same role.

- The code works once, for ten minutes; **New code** makes another. A photo of a used code is no use.
- The phone has to reach this machine: on the same network, with the cockpit listening on more than this machine (`host = "0.0.0.0"` under `[server]`, the default). The page lists the address this machine reaches the outside from, then its Tailscale address if it has one (for a phone on the same tailnet); a direct cable to another machine is left out.
- Signed in with an account, the phone gets that account's session: a new password or removing the account signs it out. Without one (on a trusted network, or with the token), the phone gets a session of its own; an admin signs all those out at once with **Sign them out** on the same page.

## Good to know

- A new role takes hold at once, also on pages that are open. Removing an account or giving it a new password signs it out everywhere. A camera already coming over WebRTC plays until that page is closed.
- Ten wrong passwords from one address in ten minutes, and that address has to wait.
- The last way in as an admin cannot be taken away by mistake: the page refuses.
- **Everybody's password is forgotten?** On the server, set `AMR_COCKPIT_TOKEN`, start the cockpit again and sign in with the token. Or stop it, delete `accounts.json` in the data folder and start it again: all accounts are gone then, and the trusted networks can do everything again.
- Passwords are stored as salted scrypt hashes in `accounts.json` in the data folder, readable only by the user the server runs as.
- Passwords cross the network as they are unless the page is on HTTPS: put a proxy such as `tailscale serve` in front when the network is not your own.
