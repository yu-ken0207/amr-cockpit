"""Reports to hand on (reports.py, report_pdf.py, docs/reports.md): where a spot is in words, a night of several
stretches, the formal numbers, CSV, and the downloads from the server."""
import time
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from amr_cockpit import protocol as P
from amr_cockpit import reports as R
from amr_cockpit.adapters.mock import MockAdapter
from amr_cockpit.config import Config
from amr_cockpit.server import Cockpit, create_app

ZH = R.text("zh-TW")
DAY = date(2026, 3, 2)


def at(day: int, hhmm: str) -> float:
    h, m = hhmm.split(":")
    return datetime(2026, 3, day, int(h), int(m)).timestamp()


def walk(a: str, b: str, day: int = 2, path=((0.0, 0.0), (4.0, 0.0))) -> P.SentryWalk:
    return P.SentryWalk(started=at(day, a), ended=at(day, b), distance=4.0, points=2, path=list(path))


def sources(sessions=(), runs=(), rows=(), restarts=("02:50", "03:20")) -> R.Sources:
    return R.Sources(sessions=list(sessions), runs=list(runs), health_rows=lambda a, b: [r for r in rows if a <= r["t"] <= b],
                     errors=lambda rows, a, b: [], sentry=P.SentrySettings(start="22:00", end="06:00"),
                     restarts=restarts, places=[], routes=[], lang="zh-TW")


def test_a_spot_is_told_by_the_nearest_named_place_and_the_way_on_the_map():
    where = R.Where([("會議室", 0.0, 0.0), ("印表機區", 20.0, 0.0)], ZH)
    assert where(0.5, 0.5) == "會議室旁"
    assert where(0.0, 5.0) == "會議室上方約 5 公尺"
    assert where(-3.0, -3.0) == "會議室左下方約 4 公尺"
    assert where(16.0, 0.0) == "印表機區左方約 4 公尺"
    assert R.Where([], ZH)(1.0, 2.0) == "地圖上 (1.0, 2.0)"
    en = R.Where([("the kitchen", 0.0, 0.0)], R.text("en"))
    assert en(3.0, 0.0) == "3 m right of the kitchen"


def test_the_named_places_are_the_stops_of_routes_on_that_map_then_saved_places():
    route = P.PatrolRoute(id="r", name="r", map_id="m1", stops=[P.PatrolStop(id="s1", name="會議室", x=1.0, y=2.0)])

    class Place:
        def __init__(self, name, x, y):
            self.name, self.x, self.y = name, x, y
    places = [Place("會議室", 9.0, 9.0), Place("茶水間", 5.0, 5.0)]
    assert R.landmarks(places, [route], "m1") == [("會議室", 1.0, 2.0), ("茶水間", 5.0, 5.0)]
    assert R.landmarks(places, [route], "other") == [("會議室", 9.0, 9.0), ("茶水間", 5.0, 5.0)]


def test_a_night_counts_its_stretches_together_and_the_time_on_its_own():
    first = P.SentrySession(id="a", trigger="schedule", started=at(2, "22:00"), until=at(3, "06:00"), ended=at(3, "03:05"),
                            outcome="handed_over", points=10, seen=9, unreachable=[(1.0, 1.0)],
                            walks=[walk("22:10", "22:25"), walk("22:40", "22:55")], unseen_s=1800.0, unseen_at=(2.0, 0.0))
    second = P.SentrySession(id="b", trigger="schedule", started=at(3, "03:12"), until=at(3, "06:00"), ended=at(3, "06:00"),
                             outcome="done", points=10, seen=10, unreachable=[(1.0, 1.0), (5.0, 5.0)],
                             walks=[walk("03:20", "03:35", day=3)], home_failed=[at(3, "05:09")],
                             events=[P.SentryEvent(id="e1", kind="person", at=at(3, "04:00"), from_x=0, from_y=0, heading=0)])
    elsewhere = P.SentrySession(id="c", trigger="manual", started=at(4, "12:00"), until=at(4, "13:00"))
    n = R.night(sources([second, first, elsewhere]), DAY)
    assert [s.id for s in n.sessions] == ["a", "b"]
    assert n.walking_s == 45 * 60 and n.walks == 3
    assert n.span_s == (at(3, "03:05") - at(2, "22:00")) + (at(3, "06:00") - at(3, "03:12"))
    assert (n.points, n.seen) == (10, 10)  # the best stretch
    assert n.unreached == [(1.0, 1.0), (5.0, 5.0)] and n.unseen_s == 1800.0
    assert n.own == [(at(3, "03:05"), at(3, "03:12"))]
    lines = [text for _, text in R.night_lines(n, ZH)]
    assert lines[0] == "開始一段哨兵（排程）" and "這段結束：交給機器人自主" in lines and "回充電座失敗，稍後再試" in lines


def test_availability_leaves_out_the_daily_restart_and_counts_errors_as_not_available():
    rows = [{"t": at(3, "02:00"), "up": True, "battery": 80, "errors": []},
            {"t": at(3, "02:01"), "up": True, "battery": 79, "errors": [14606]},
            {"t": at(3, "02:02"), "up": False, "battery": 0, "errors": []},
            {"t": at(3, "03:00"), "up": False, "battery": 0, "errors": []},  # restarting: not counted
            {"t": at(3, "03:30"), "up": True, "battery": 81, "errors": []}]
    a = R.availability(rows, ("02:50", "03:20"))
    assert (a.samples, a.counted, a.up, a.ok, a.battery_min) == (5, 4, 3, 2, 79)
    assert a.share == 0.5
    assert R.availability(rows, None).counted == 5
    assert R.in_restart(at(3, "23:55"), ("23:50", "00:10")) and R.in_restart(at(3, "00:05"), ("23:50", "00:10"))


def run(rid, day, outcome, reached=2, stops=2, trigger="schedule", trial=False):
    return P.PatrolRun(id=rid, route="r", name="辦公室", trial=trial, trigger=trigger, started=at(day, "06:00"), ended=at(day, "06:10"),
                       outcome=outcome, stops=[P.PatrolRunStop(id=f"s{i}", name="會議室" if i else "印表機區", x=float(i), y=0.0, note="",
                                                                state="reached" if i < reached else "skipped") for i in range(stops)])


def test_a_span_counts_every_scheduled_run_and_ranks_the_places_not_reached():
    runs = [run("1", 2, "completed"), run("2", 3, "incomplete", reached=1), run("3", 4, "missed", stops=0),
            run("4", 5, "aborted", reached=0), run("5", 5, "completed", trigger="manual"), run("6", 5, "completed", trial=True)]
    s = P.SentrySession(id="a", trigger="schedule", started=at(2, "22:00"), until=at(3, "06:00"), ended=at(3, "06:00"),
                        outcome="done", points=10, seen=8, unreachable=[(1.0, 0.0)], walks=[walk("22:10", "22:20")])
    p = R.period(sources([s], runs), date(2026, 3, 1), date(2026, 3, 5), R.Where([("會議室", 1.0, 0.0)], ZH))
    assert len(p.scheduled) == 4 and len(p.manual) == 1  # the trial run is left out
    assert p.done == 2  # completed and incomplete; missed and aborted are not
    assert (p.reached, p.stops) == (3, 6)  # runs that set off: 2 + 1 + 0 of 2 + 2 + 2
    assert p.unreached[0] == ("巡檢：會議室", 2, (1.0, 0.0)) and ("哨兵：會議室旁", 1, (1.0, 0.0)) in p.unreached
    days = R.per_day(p, None)
    assert [d["scheduled"] for d in days] == [0, 1, 1, 1, 1] and days[1]["walking_h"] == pytest.approx(10 / 60)


def test_csv_opens_in_a_spreadsheet_with_the_page_language():
    n = R.night(sources([P.SentrySession(id="a", trigger="schedule", started=at(2, "22:00"), until=at(3, "06:00"),
                                         ended=at(3, "06:00"), outcome="done", walks=[walk("22:10", "22:20")])]), DAY)
    body = R.night_csv(n, R.Where([], ZH), ZH).decode("utf-8")
    assert body.startswith("\ufeff時間,類別,內容,位置,x,y") and "行走" in body


def make(tmp_path, lang="zh-TW"):
    ck = Cockpit(Config(data_dir=tmp_path, web_dir=tmp_path / "web", token="tok"), MockAdapter())
    ck.refresh_map()
    ck.patrol_settings.update(P.PatrolSettingsUpdate(events=ck.patrol_settings.events(), messages=P.MessageSettings(language=lang)))
    c = TestClient(create_app(ck))
    assert c.post("/api/login", json={"password": "tok"}).status_code == 200
    return ck, c


def test_the_server_gives_a_night_a_span_and_a_run_as_csv_and_pdf(tmp_path):
    pytest.importorskip("fpdf")
    ck, c = make(tmp_path)
    try:
        now = time.time()
        day = datetime.fromtimestamp(now - 86400).date()
        a, b = R.night_bounds(day, ck.patrol_settings.sentry())
        ck.sentry_store.save(P.SentrySession(id=time.strftime("%Y%m%d-%H%M%S", time.localtime(a)), trigger="schedule",
                                             started=a, until=b, ended=b, outcome="done", map_id=ck.map_id, points=5, seen=4,
                                             unreachable=[(1.0, 1.0)], walks=[P.SentryWalk(started=a + 60, ended=a + 960,
                                                                                         path=[(0.0, 0.0), (2.0, 1.0)])]))
        csv = c.get(f"/api/reports/night/{day}.csv")
        assert csv.status_code == 200 and csv.headers["content-type"].startswith("text/csv")
        assert csv.text.startswith("\ufeff時間")
        pdf = c.get(f"/api/reports/night/{day}.pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
        assert f'sentry-{day}.pdf' in pdf.headers["content-disposition"]
        span = c.get("/api/reports/period.pdf", params={"from": str(day), "to": str(day)})
        assert span.status_code == 200 and span.content.startswith(b"%PDF")
        assert c.get("/api/reports/period.csv", params={"from": "2026-03-05", "to": "2026-03-01"}).status_code == 400
        assert c.get("/api/reports/night/yesterday.csv").status_code == 400
        assert c.get("/api/reports/run/none.pdf").status_code == 404
    finally:
        ck.close()


def test_without_the_extra_a_pdf_says_how_to_get_it(tmp_path, monkeypatch):
    from amr_cockpit import report_pdf

    def missing():
        raise report_pdf.Unavailable("pip install 'amr-cockpit[report]'")
    monkeypatch.setattr(report_pdf, "_fpdf", missing)
    ck, c = make(tmp_path)
    try:
        r = c.get(f"/api/reports/night/{date.today()}.pdf")
        assert r.status_code == 501 and r.json()["detail"] == "report_extra"
        assert c.get(f"/api/reports/night/{date.today()}.csv").status_code == 200
    finally:
        ck.close()


def test_a_summary_message_links_its_report(tmp_path):
    from amr_cockpit.alerts import Alerts
    sent = []

    class Channels:
        def post(self, urgent, embed, image=None):
            sent.append(embed)

    ck, _ = make(tmp_path)
    try:
        ck.patrol_settings.update(P.PatrolSettingsUpdate(events=ck.patrol_settings.events(), messages=P.MessageSettings(language="zh-TW", link="https://cockpit.example")))
        alerts = Alerts(ck.patrol_settings, Channels(), lambda *a: None)
        alerts.where = lambda x, y: "會議室旁"
        s = P.SentrySession(id="a", trigger="schedule", started=at(2, "22:00"), until=at(3, "06:00"), ended=at(3, "06:00"),
                            outcome="done", unreachable=[(1.0, 1.0)])
        alerts.sentry_summary(s, s.started, True)
        body = sent[-1]["description"]
        assert "報告（PDF）：https://cockpit.example/?report=night/2026-03-02" in body and "會議室旁" in body
    finally:
        ck.close()
