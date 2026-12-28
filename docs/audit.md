# Audit log

The cockpit keeps who signed in, drove, started or stopped what and changed which setting, when, and from which address and device. Admins read it in **Settings › Audit log** and save it as CSV, for example for a security review.

## What is kept

| Kind | What |
|---|---|
| Signed in, signed out | with a password or the phone QR code |
| Wrong password | the name tried, and where from |
| Changed | every request that changes something: settings, accounts, channels, keep-out zones, routes, the robot connection, incidents taken and closed, the sentry |
| Command | what is sent from the page to the robot: patrols started, paused and stopped, the emergency stop, going home, the sentry and guard, the volume, and the rest |
| Drove | one entry for each time somebody had the controls: from when to when and how far the robot went |

Each entry has the time, the account and its role, the address, the device (the system and browser, for example "iPhone Safari"), and whether it was done or refused. A request the account may not make is kept as refused.

What is not kept:

- What was typed into a request. Passwords, tokens and channel secrets never reach the log; a command keeps only its own small fields (which route, which volume).
- Looking. Opening pages, reading records and downloading reports are not kept, but for one thing: an unmasked photo of a guard ([docs/guard.md](guard.md)).
- Each key press while driving; the drive is one entry. The drive records ([docs/drive-records.md](drive-records.md)) keep the detail.
- Previews that change nothing, such as planning a route on the map before driving it.

On a trusted network without sign-in an entry has no name, only the address.

## Reading it

**Settings › Audit log** shows the last seven days, newest first. Choose other days, one person or one kind. **Save as CSV** saves what is shown, with every field. Only admins see the page and the API.

| Request | Gives |
|---|---|
| `GET /api/audit?from=2026-12-01&to=2026-12-07&who=ann&action=drive` | entries as JSON, newest first, at most 5000; every parameter is optional |
| `GET /api/audit/csv` | the same as CSV (UTF-8 with BOM, so spreadsheets read it) |

`action` is one of `login`, `login_failed`, `logout`, `request`, `command`, `drive`.

## Where it is kept

In `audit/` in the data folder, one file of JSON lines a month (`2026-12.jsonl`). Months older than a year are deleted once a day. Back the folder up with the rest of the data folder if you need it kept longer.
