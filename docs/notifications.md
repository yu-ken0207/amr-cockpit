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
  "title": "[High] Someone lying on the floor",
  "text": "Seen from the corridor.",
  "fields": {"Route": "Night round", "Where": "Printer", "Time": "22:14"},
  "url": "http://192.0.2.10:8960",
  "mention": true,
  "at": 1797385962.1
}
```

With a photo it is `multipart/form-data` instead: the JSON in the part `message`, the JPEG in the part `photo`. Any 2xx answer counts as delivered.

## When something is in the way

- **No network**: messages wait in order and go out once it is back, for up to three days. Each says when it was made.
- **One channel fails**: the others are not held up.
- **A message is refused** (a wrong token, a deleted channel): it is not tried again. **Send a test message** shows the reason.
- URLs and tokens are stored in `patrol/channels.json` in the data folder, readable only by the user the server runs as. The page only gets their last four characters back.
