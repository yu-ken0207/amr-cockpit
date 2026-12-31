# Incidents

An alert somebody has to see to becomes an incident: its message links to it, somebody takes it, and closes it with what it was. Until somebody takes it, it is told again every few minutes, and then once to another channel. With no channel set up it is kept on the page all the same. The reports count how soon incidents were taken and closed, and how many were false alarms.

## Which alerts

**Settings › Incidents** lists the kinds. By default somebody lying on the floor and smoke or flames are incidents; the others can be switched on:

| Kind | From |
|---|---|
| Somebody lying on the floor | patrols, the sentry, the assistant while a task runs |
| Smoke or flames | patrols, the sentry, the assistant while a task runs |
| Somebody there after hours | patrols, the sentry, the guard (a person it was sure of) |
| Something new in the way, something gone, a door left open, a check that failed, events of your own | patrols |
| The robot stuck where it stands | the sentry |

Alerts of the other kinds are told as before, and are not incidents. An alert of the same thing while its incident is open (the same stop of a run, the same thing the sentry saw) is the same incident. Somebody lying down perhaps, which the sentry tells without the mention and does not guard, is not an incident; smoke seen again after somebody saw to it is not a new one.

## Taking and closing one

The link of an incident's message opens the cockpit on it (set **Settings › Notifications › Link in messages**, or it has none). Open incidents are also on the home screen (*2 open incidents*) and in **Records**.

- **I'm on it** says somebody is on it. The channels are told who, so nobody else goes.
- **Close** asks what it was:
  - **Real**, with a line on what was done;
  - **False alarm**: nothing was there;
  - **Fixed thing**: something that stands there. The sentry and the assistant do not tell about that place again (as **Mark as fixed** on the sentry's record), and a patrol's change or finding is marked as normal.
  The channels are told who closed it and how.

Anyone signed in may take and close incidents, viewers too: whoever is on duty may not drive the robot. Pressing **Mark as fixed** on a sentry record, or **This is normal** on a patrol's change or finding, closes its open incident as a fixed thing.

### While the sentry guards it

The sentry stays facing somebody lying down or smoke until somebody says go on (docs/sentry.md). Taking the incident leaves it there. Closing it asks what the robot does next: **Continue sentry**, **Back to the dock**, or leave it as it is; that takes an operator. **Continue sentry** and **Back to the dock** on the sentry's panel work as before, and count as somebody taking the incident.

### While a task is on hold for it

The assistant's task waits when it sees somebody lying on the floor or smoke ([docs/assistant.md](assistant.md#what-it-keeps-an-eye-on)). Closing the incident asks the same: **Go on with the task**, **Back to the dock**, or leave it as it is.

## When nobody takes it

Every **remind** minutes (5) while nobody has taken it, the message goes out again with the mention, up to **at most** times (3). When the sentry gives up waiting at about the time of a reminder, its message is that reminder, not one more. After the last one it goes once to the **then tell** channel, also when that channel is off for other messages: set up a manager's LINE, switch it off, and choose it here, and it gets only these. An on-call service that takes a webhook can be the webhook channel.

## Over HTTP

```
GET  /api/incidents                 # newest first
GET  /api/incidents/<id>
POST /api/incidents/<id>/take
POST /api/incidents/<id>/close      {"outcome": "real" | "false_alarm" | "fixed_thing", "note": "...", "then": "continue" | "home" | null}
```

The page's state carries `incidents` (`open`, `waiting`, `rev`), and `rev` changes whenever an incident does. Incidents are kept in `data/incidents/`, one file each; closed ones go after 400 days.

## In the reports

A span's report has *Incidents*: how many, closed as real, false alarm or fixed thing, still open, the time on average until somebody took them and until they were closed, and how many nobody took within the reminder time. The false alarm rate is the incidents closed as a false alarm or a fixed thing over those closed. Each event of a sentry night says what became of its incident. See docs/reports.md.
