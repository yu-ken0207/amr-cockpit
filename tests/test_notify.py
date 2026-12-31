"""Where messages go (notify.py): what each channel is sent, kept secret, and waiting for the network. Nothing here
reaches a real service: urlopen is replaced."""
import io
import json
import threading
import time
import urllib.error

import pytest
from fastapi.testclient import TestClient

from amr_cockpit import notify
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.notify import ChannelError, Channels, ChannelStore, telegram_chats
from amr_cockpit.protocol import ChannelUpdate
from amr_cockpit.server import Cockpit, create_app

DISCORD = "https://discord.com/api/webhooks/0/example-token"
SLACK = "https://hooks.slack.com/services/T000/B000/example"
TELEGRAM = "1234567:" + "x" * 35  # shaped like a bot's token
LINE = "y" * 60
MESSAGE = {"title": "[High] Smoke", "description": "by the <printer> & door", "color": 0xFF453A,
           "data": {"Where": "Printer"}, "url": "http://robot:8960"}
JPG = b"\xff\xd8jpg"


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def net(monkeypatch):
    """What was sent; `net.replies` holds what to answer, or raise, next (nothing: all went well)."""
    class Net:
        sent, replies, got = [], [], threading.Semaphore(0)

        def urlopen(self, req, timeout):
            self.sent.append(req)
            self.got.release()
            r = self.replies.pop(0) if self.replies else b"{}"
            if isinstance(r, Exception):
                raise r
            return Reply(r)
    n = Net()
    n.sent, n.replies = [], []
    monkeypatch.setattr(notify.urllib.request, "urlopen", n.urlopen)
    monkeypatch.setattr(notify, "RETRY_S", (0.01, 0.02))
    return n


def refused(code, body=b"", **headers):
    return urllib.error.HTTPError("https://example.com", code, "no", headers, io.BytesIO(body))


def store(tmp_path, **channels):
    st = ChannelStore(tmp_path)
    for kind, u in channels.items():
        st.put(kind, ChannelUpdate(**u))
    return st


def send(st, net, kind, mention=True, image=None, message=MESSAGE, made=None):
    ok, why = notify.SEND[kind](st.get(kind), mention, message, image, made or time.time())
    return ok, why, net.sent[-1]


def test_discord_gets_a_card_with_the_photo_attached(tmp_path, net):
    st = store(tmp_path, discord={"secret": DISCORD, "mention": "@here"})
    ok, _, req = send(st, net, "discord", image=JPG)
    assert ok and req.full_url == DISCORD and req.get_header("User-agent").startswith("amr-cockpit/")
    assert b'name="payload_json"' in req.data and b'"attachment://photo.jpg"' in req.data and JPG in req.data
    body = json.loads(send(st, net, "discord", mention=False)[2].data)
    assert body["content"] == "" and "data" not in body["embeds"][0] and "timestamp" in body["embeds"][0]


def test_slack_gets_a_card_with_its_own_escapes(tmp_path, net):
    st = store(tmp_path, slack={"secret": SLACK, "mention": "<!here>"})
    body = json.loads(send(st, net, "slack", image=JPG)[2].data)
    card = body["attachments"][0]
    assert body["text"] == "<!here>" and card["text"] == "by the &lt;printer&gt; &amp; door"
    assert card["color"] == "#ff453a" and card["title_link"] == "http://robot:8960"
    assert json.loads(send(st, net, "slack", mention=False)[2].data)["text"] == ""


def test_telegram_gets_the_photo_with_the_text_under_it_or_after_it_when_long(tmp_path, net):
    st = store(tmp_path, telegram={"secret": TELEGRAM, "target": "-100123"})
    _, _, req = send(st, net, "telegram", image=JPG)
    assert req.full_url.endswith("/sendPhoto") and JPG in req.data and b"by the" in req.data and b"-100123" in req.data
    body = json.loads(send(st, net, "telegram", mention=False)[2].data)
    assert body["disable_notification"] and body["text"].startswith("[High] Smoke\nby the <printer>")  # plain text: no escapes
    net.sent.clear()
    send(st, net, "telegram", image=JPG, message={**MESSAGE, "description": "x" * 2000})
    assert [r.full_url.rsplit("/", 1)[1] for r in net.sent] == ["sendPhoto", "sendMessage"]


def test_line_goes_to_whom_it_is_told_or_to_every_friend(tmp_path, net):
    st = store(tmp_path, line={"secret": LINE})
    _, _, req = send(st, net, "line", image=JPG)
    body = json.loads(req.data)
    assert req.full_url.endswith("/message/broadcast") and "to" not in body and not body["notificationDisabled"]
    assert req.get_header("Authorization") == f"Bearer {LINE}"
    st.put("line", ChannelUpdate(target="U" + "0" * 32))
    _, _, req = send(st, net, "line")
    assert req.full_url.endswith("/message/push") and json.loads(req.data)["to"] == "U" + "0" * 32


def test_a_webhook_of_ones_own_gets_json_and_the_photo_beside_it(tmp_path, net):
    st = store(tmp_path, webhook={"secret": "http://192.0.2.5:5678/hook"})
    body = json.loads(send(st, net, "webhook", made=1000.0)[2].data)
    assert body == {"title": "[High] Smoke", "text": "by the <printer> & door", "mention": True, "at": 1000.0,
                    "fields": {"Where": "Printer"}, "url": "http://robot:8960"}
    req = send(st, net, "webhook", image=JPG)[2]
    assert b'name="message"' in req.data and b'name="photo"; filename="photo.jpg"' in req.data


def test_a_late_message_in_plain_text_says_when_it_was_made(tmp_path, net):
    st = store(tmp_path, line={"secret": LINE})
    made = time.time() - 3600
    assert time.strftime("%m-%d %H:%M", time.localtime(made)) in json.loads(send(st, net, "line", made=made)[2].data)["messages"][0]["text"]


def test_a_channel_with_too_many_messages_is_waited_for_unless_it_says_the_month_is_over(tmp_path, net):
    st = store(tmp_path, discord={"secret": DISCORD}, slack={"secret": SLACK}, line={"secret": LINE},
               telegram={"secret": TELEGRAM, "target": "1"})
    for kind, r in [("discord", refused(429, b'{"retry_after": 0.01}')), ("slack", refused(429, **{"Retry-After": "0.01"})),
                    ("telegram", refused(429, b'{"parameters": {"retry_after": 0.01}}'))]:
        net.sent.clear()
        net.replies[:] = [r]
        assert send(st, net, kind)[0] and len(net.sent) == 2
    net.sent.clear()
    net.replies[:] = [refused(429, b'{"message": "You have reached your monthly limit."}')]
    ok, why, _ = send(st, net, "line")
    assert not ok and why == "HTTP 429 (You have reached your monthly limit.)" and len(net.sent) == 1


def test_messages_wait_for_the_network_and_go_out_in_order(tmp_path, net):
    ch = Channels(store(tmp_path, discord={"secret": DISCORD}))
    net.replies[:] = [urllib.error.URLError(OSError("Network is unreachable"))] * 3
    ch.post(False, {"title": "first"})
    ch.post(False, {"title": "second"})
    assert all(net.got.acquire(timeout=5) for _ in range(5))
    assert b'"first"' in net.sent[3].data and b'"second"' in net.sent[4].data


def test_one_channel_down_holds_up_no_other_and_a_refusal_is_not_tried_again(tmp_path, net):
    ch = Channels(store(tmp_path, discord={"secret": DISCORD}, slack={"secret": SLACK}, line={"secret": LINE, "on": False}))
    real = net.urlopen

    def urlopen(req, timeout):
        real(req, timeout)
        if req.full_url == DISCORD:
            raise refused(400)
        return Reply(b"ok")
    notify.urllib.request.urlopen = urlopen  # put back by the fixture's monkeypatch
    ch.post(False, {"title": "x"})
    assert net.got.acquire(timeout=5) and net.got.acquire(timeout=5)
    time.sleep(0.2)
    assert sorted(r.full_url for r in net.sent) == [DISCORD, SLACK]  # each once, and nothing to the one switched off


def test_what_cannot_be_used_is_refused_and_secrets_stay_in_a_file_of_their_own(tmp_path):
    st = store(tmp_path, discord={"secret": DISCORD, "mention": "@here"})
    for kind, u in [("discord", {"secret": "https://example.com/api/webhooks/1/x"}), ("slack", {"secret": DISCORD}), ("line", {}),
                    ("line", {"secret": LINE + "\r\nHost: x"}), ("webhook", {"secret": "file:///etc/passwd"}),
                    ("telegram", {"secret": TELEGRAM}), ("line", {"secret": LINE, "target": "me"})]:
        with pytest.raises(ChannelError):
            st.put(kind, ChannelUpdate(**u))
    assert st.path.stat().st_mode & 0o777 == 0o600
    st.put("discord", ChannelUpdate(mention="@everyone"))  # no secret given: the stored one stays
    assert st.get("discord")["secret"] == DISCORD
    info = {c.kind: c for c in st.info()}
    assert info["discord"].ready and info["discord"].hint == "oken" and not info["slack"].ready
    st.remove("discord")
    assert not Channels(st).ready()


def test_the_old_discord_webhook_is_brought_over_with_its_mention(tmp_path):
    (tmp_path / "patrol").mkdir()
    (tmp_path / "patrol" / "discord_webhook").write_text(DISCORD + "\n")
    (tmp_path / "patrol" / "settings.json").write_text('{"discord": {"mention": "<@42>"}}')
    assert ChannelStore(tmp_path).get("discord") == {"on": True, "secret": DISCORD, "mention": "<@42>", "target": ""}
    assert not (tmp_path / "patrol" / "discord_webhook").exists()


def test_who_wrote_to_the_bot_can_be_picked(net):
    net.replies[:] = [json.dumps({"ok": True, "result": [
        {"update_id": 1, "message": {"chat": {"id": 42, "first_name": "Ann", "type": "private"}}},
        {"update_id": 2, "my_chat_member": {"chat": {"id": -100, "title": "Night shift", "type": "group"}}},
        {"update_id": 3, "message": {"chat": {"id": 42, "first_name": "Ann", "type": "private"}}}]}).encode(), refused(401)]
    assert [(c.id, c.name) for c in telegram_chats(TELEGRAM)] == [("42", "Ann"), ("-100", "Night shift")]
    with pytest.raises(ChannelError, match="bad_secret"):
        telegram_chats(TELEGRAM)


def test_the_page_sets_channels_up_and_never_gets_a_secret_back(tmp_path, net):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok"), MockAdapter())
    c = TestClient(create_app(ck))
    c.post("/api/login", json={"password": "tok"})
    got = c.put("/api/channels/slack", json={"secret": SLACK, "mention": "<!here>"})
    assert got.status_code == 200 and SLACK not in got.text and [x["kind"] for x in got.json() if x["ready"]] == ["slack"]
    assert c.put("/api/channels/slack", json={"secret": "http://example.com"}).json() == {"detail": "bad_secret"}
    assert c.put("/api/channels/pager", json={"secret": "x"}).status_code == 422
    net.replies[:] = [refused(404, b"no_service")]
    assert c.post("/api/channels/slack/test").json() == {"ok": False, "detail": "HTTP 404 (no_service)"}
    assert c.post("/api/channels/slack/test").json()["ok"]
    assert not any(x["ready"] for x in c.delete("/api/channels/slack").json())


def test_a_channels_server_in_trouble_is_tried_again_and_the_others_go_by(tmp_path, net):
    ch = Channels(store(tmp_path, discord={"secret": DISCORD}))
    net.replies[:] = [refused(503), refused(502)]
    ch.post(False, {"title": "first"})
    assert all(net.got.acquire(timeout=5) for _ in range(3))
    assert all(b'"first"' in r.data for r in net.sent)
    real = net.urlopen

    def urlopen(req, timeout):  # it cannot take one of them, ever
        real(req, timeout)
        if b'"bad"' in req.data:
            raise refused(500)
        return Reply(b"{}")
    notify.urllib.request.urlopen = urlopen
    ch.post(False, {"title": "bad"})
    ch.post(False, {"title": "second"})
    ch.post(False, {"title": "third"})
    deadline = time.time() + 5
    while time.time() < deadline and not any(b'"third"' in r.data for r in net.sent):
        time.sleep(0.01)
    assert any(b'"second"' in r.data for r in net.sent) and any(b'"third"' in r.data for r in net.sent)


def test_too_many_messages_is_tried_again_and_a_months_used_up_is_not():
    assert notify._passing("rate limited") and notify._passing("HTTP 503 (down)") and notify._passing("HTTP 408")
    assert not notify._passing("HTTP 429 (You have reached your monthly limit.)") and not notify._passing("HTTP 400")
