# Security

AMR Cockpit moves a real robot, so a security problem can also be a safety problem. Thank you for reporting one privately.

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private reporting instead: the **Security** tab of this repository, then **Report a vulnerability**. Include what an attacker can do, how to reproduce it, and the version or commit you tested.

You should hear back within a week. Once a fix is ready we will publish it together with an advisory that credits you, unless you prefer not to be named.

## Supported versions

Only the latest release and the `main` branch get security fixes.

## What counts

Examples of what we want to hear about:

- Driving the robot, stopping a patrol, or releasing the emergency stop without being allowed to (bypassing `[auth]`, the token, or `allow_networks`), or doing more than an account's role allows (see [docs/accounts.md](docs/accounts.md)). The emergency stop is open to every role on purpose.
- Reaching patrol photos before people are masked, or calling the agent API, from an address outside `[agent] allow_networks`.
- Reading files or running commands on the server through the web page, the WebSocket or the REST endpoints.
- Leaking passwords, the sign-in token, webhook addresses or other secrets from the configuration.

Not a vulnerability in AMR Cockpit itself:

- The robot's own API being open on the network (the Kachaka API has no password; turn it off when you are not using it).
- Running with sign-in turned off (`token = ""`) on a network you do not trust, or exposing the cockpit to the internet without a proxy. See [Configuration](docs/setup.md#configuration).
- The limits listed in [Safety: what it does and does not do](README.md#safety-what-it-does-and-does-not-do). AMR Cockpit is not a safety-rated system.

## Running it safely

- Keep `allow_networks` to this machine, and give everyone else an account with the role they need. A `token` (or `AMR_COCKPIT_TOKEN`) is an admin's key: make it long and random, and do not hand it round.
- For HTTPS, put a proxy on the same machine in front of the cockpit (for example `tailscale serve`). Do not put the cockpit on the public internet.
- Keep someone responsible for the robot's surroundings whenever it can move.
