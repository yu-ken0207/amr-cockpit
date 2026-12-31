# Notifications

The cockpit sends a message when a patrol, the sentry or the guard finds something, when the robot stops answering, or when somebody has to go and look. Set up where messages go in **Settings › Notifications**. Several channels can be on at once; each gets every message.

| Channel | Photo in the message | Calls somebody when action is needed |
|---|---|---|
| Discord | yes | mention (`@here`, a role, a person) |
| Telegram | yes | with sound; other messages arrive silently |
| Slack | no, the link instead | mention (`<!here>`, a person) |
| LINE | no, the link instead | with sound; other messages arrive silently |
| Your own program (webhook) | yes | `"mention": true` in the JSON |

People are masked in photos. Set **Link in messages** to the address people open the cockpit at, so a message leads to the live camera or the record.

## What is sent

**At once, one sentence each**, with the photo: what was found and where, by the nearest patrol stop or saved place. *🚨 By the printer: smoke or flames, the robot stays and watches.* The link opens the record, the live camera or the incident; everything else is there. Only what somebody should know now is sent this way; everyday changes are written down.

### The morning message

One message a day, at the time set in **Settings › Notifications** (07:00; it can be switched off), in place of a summary after every run and every night of the sentry:

- **A quiet night**: *Last night: nothing found. The sentry went out 14 times. 06:00 Morning round: all 12 stops normal.*
- **Something to look at**: each thing told since the last one, with what came of it: nobody has confirmed it, somebody is on it, closed as real, a false alarm or a fixed thing.
- **What was not looked at** is always said: stops not reached, photos too poor to tell or not judged, a patrol or a sentry that did not set off and why, points the sentry could not get to, and the hours the model did not answer. Its title then says that not everything was looked at, so that a night nobody watched never reads as a quiet one.
- Changes only written down are counted.

It waits up to 45 minutes for a patrol that is still out. When the cockpit was not running at the time, it goes out up to three hours late, and later than that it goes into the next one. Nothing is sent when neither the sentry nor a patrol was to go out. Code: `amr_cockpit/digest.py`.

## Setting each up

**Discord.** In the channel: *Edit channel › Integrations › Webhooks*. Make one and paste its URL.

**Slack.** At [api.slack.com/apps](https://api.slack.com/apps) make an app, turn on *Incoming Webhooks*, add one to the channel and paste its URL. To mention the channel write `<!here>`; for a person, `<@` then their member ID and `>`.

**Telegram.**
1. Write to `@BotFather`, send `/newbot` and paste the token it gives you.
2. Write anything to the new bot. For a group, add the bot to it and send `/start` there.
3. Press **Find my chat** and pick the chat.

**LINE.**
1. In the [LINE Developers console](https://developers.line.biz/console/) make a *Messaging API* channel and issue a channel access token. Paste it.
2. Add the channel's account as a friend. With the ID left empty, messages go to every friend of the account; to send to one person or group, enter its ID (it starts with `U`, `C` or `R`).

LINE accounts have a monthly number of messages, counted per person who gets one. When it is used up, messages are not sent and the server's log says so.

**Your own program.** The cockpit sends a `POST` to the address:

```json
{
  "title": "🚨 Printer: someone lying on the floor",
  "text": "",
  "fields": {"Route": "Night round", "Where": "Printer", "Time": "22:14"},
  "url": "http://192.0.2.10:8960",
  "mention": true,
  "at": 1797385962.1
}
```

`fields` has the sentence's parts for messages about something found, named in the language of the messages, and is empty for others. With a photo it is `multipart/form-data` instead: the JSON in the part `message`, the JPEG in the part `photo`. Any 2xx answer counts as delivered.

## When something is in the way

- **No network**: messages wait in order and go out once it is back, for up to three days. Each says when it was made.
- **One channel fails**: the others are not held up.
- **A channel's server is in trouble** (HTTP 5xx), or it has had too many messages: tried again likewise, at most a minute apart. The messages behind that one go out meanwhile.
- **A message is refused** (a wrong token, a deleted channel): it is not tried again. **Send a test message** shows the reason.
- URLs and tokens are stored in `patrol/channels.json` in the data folder, readable only by the user the server runs as. The page only gets their last four characters back.
