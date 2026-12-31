# On its own when the link drops

The cockpit runs on a machine beside the robot. When the robot cannot reach that machine (the Wi-Fi down, the machine off or restarting), a small agent on the robot takes over: it carries on with what the cockpit was doing, sends the robot home otherwise, and keeps the night's schedule. When the link comes back it hands the robot back at once and sends its records, which then show in the cockpit like any other.

This works with Kachaka for now: the agent runs in the robot's Playground, the container Kachaka offers for programs of your own. It needs no root and touches nothing outside the Playground.

## What it does

The agent asks the cockpit for a lease every 5 seconds. Each answer:

- says the cockpit is there;
- brings the settings that changed: routes and their schedules, the sentry's areas and hours, keep-out zones, maps, the patrol settings (the copy lives in the agent's own folder);
- brings the notification channels, sealed (see below);
- says what the cockpit is doing: a patrol and the stop it is at, the sentry.

When no answer has come for **2 minutes** (`lease_s`), the robot is on its own. The agent starts a cockpit of its own on the robot, on its copy of the settings, and:

| The cockpit was | The agent |
|---|---|
| stopped by the emergency stop | stays where it is, and so does the robot, until somebody releases it at the cockpit |
| driving a patrol | carries on from the stop it was at, along the planned route, and takes the photos |
| running the sentry (started by hand) | carries on with it until its hours end |
| running the sentry in its hours | lets it start by itself, as it does in its hours |
| doing anything else, or nothing | sends the robot home if it is off its dock |

Scheduled patrols and the sentry's hours carry on as set while the robot is on its own. A trial run is not carried on: it ends with the link.

At the same time the cockpit stops sending the robot anything: no command from the page, a schedule or a mode reaches it, so the two never drive it at once. The page shows **The robot is running offline** across the top. The cockpit's own patrol ends as "the robot was on its own", and its sentry stretch as handed to the robot's agent.

When an answer comes again, the agent stops the robot and says so on its next ask, within a second; from then on the cockpit has the robot. What the agent ran winds down meanwhile without commanding the robot any more, and its records go once it has. The agent sends each run and sentry stretch it made, and the scheduled times it handled, so they are not recorded as missed. They show in the records marked **by the robot on its own**, and a message says how many came back.

While on its own the agent asks nobody: smoke and somebody lying down are told without an agent's verdict, so look at their photos when the records come back.

### Taking the robot back by hand

If the agent stops for good (the Playground switched off, the robot's software updated) the cockpit would wait for it. **Take back** on the banner gives the robot to the cockpit at once. Use it only when you know the agent no longer drives the robot.

## Secrets on the robot

The channels' webhook addresses and bot tokens are needed on the robot to send alerts while the link is down, but they are never stored there in the clear:

- The cockpit seals them with AES-256-GCM under a key that only the cockpit keeps (`data/onboard/key`, readable by its user only). The robot stores only the sealed copy.
- The key comes with each lease, sealed with the `[onboard] token`, and the agent keeps it in memory only. The key is given only to requests from the robot's address (`[robot] kachaka.host`).
- So whoever copies the robot's disk gets nothing they can open, and whoever has the token but is not the robot gets no key.
- If the robot restarts while the cockpit cannot be reached, the agent has no key: it still carries on, and what it saw is told when its records come back.

Give the robot channels that can be taken back: a Discord webhook or a Telegram bot made for it, so that if the robot is lost you delete just that one.

## Setting it up

1. Give the cockpit a token for the agent, at least 24 characters, and restart it:

   ```toml
   [onboard]
   token = "a long random string"   # or AMR_COCKPIT_ONBOARD_TOKEN
   # lease_s = 120                  # on its own after this long without a lease (at least 30)
   ```

   `python -c "import secrets; print(secrets.token_urlsafe(32))"` makes one.

2. Install `cryptography` beside the cockpit: `pip install 'amr-cockpit[onboard]'`.

3. Switch the Playground on in the Kachaka app, and add this machine's SSH key to it (the Kachaka documentation shows how; the Playground listens on port 26500).

4. Put the agent on the robot, from the cockpit's source folder:

   ```bash
   amr-cockpit --config cockpit.toml --install-onboard
   ```

   It works out this machine's address as the robot reaches it; give it with `--onboard-cockpit-url http://192.0.2.10:8960` if that is wrong (another network card, a port forward). Over SSH it puts uv and a Python of its own into `~/amr-cockpit-onboard/` in the Playground (the Playground's Python is older than the cockpit needs), installs the cockpit there from a wheel built here, writes `onboard.toml`, adds one line to `kachaka_startup.sh` so the agent starts with the Playground, and starts it.

5. Within a few seconds the cockpit's log says `an agent asked from ... for the first time`. From then on the cockpit waits for the agent after each restart of its own, until it asks (in 5 seconds).

To take it off: `amr-cockpit --config cockpit.toml --remove-onboard` stops it, removes the line and the folder. Records it has not sent yet go with it.

Run `--install-onboard` again after updating the cockpit, so that both sides speak the same version.

## Limits

- **One direction down.** If the robot's asks reach the cockpit but the answers do not come back, the agent takes over while the cockpit thinks it has the robot. The first answer that gets through ends it. Both sides use the same 2 minutes.
- **Memory.** The Playground has 512 MB. With the simulated robot the agent's cockpit uses about 120 MB while it drives; the robot's own detector finds people, so no model of the cockpit's is loaded.
- **Turning the Playground off** in the Kachaka app turns the API off too, and the agent with it: use **Take back**.
- **Clocks.** The agent keeps the cockpit's time zone, which comes with each lease (the Playground may be set to another). Scheduled times follow the robot's clock while it is on its own; the agent's log says when it is more than a minute off the cockpit's.
- One robot per cockpit: with `[[robots]]` (several robots) `[onboard]` is not used yet.
- The agent drives the robot only through the robot's own API, as the cockpit does.
