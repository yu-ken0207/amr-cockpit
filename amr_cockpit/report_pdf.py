"""Reports as PDF (docs/reports.md): the numbers and rows of reports.py laid out on A4, with the map, the paths,
charts drawn as vectors and the photos. Needs the [report] extra (fpdf2); the font is Noto Sans TC, shipped with
the package (SIL Open Font License, fonts/OFL.txt): its variable file is cut into a regular and a bold weight once,
into the data folder, the first time a report is made.
"""
from __future__ import annotations

import io
import math
import threading
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import protocol as P
from . import reports as R

FONTS = Path(__file__).parent / "fonts"
VARIABLE = FONTS / "NotoSansTC-VF.ttf"
INK, SUB, LINE, ACC, BAD, OK = (28, 28, 30), (110, 110, 118), (220, 220, 226), (0, 102, 204), (200, 40, 40), (30, 130, 70)
WALK_C, PATROL_C, PAUSE_C, OWN_C, REST_C = (40, 90, 220), (30, 130, 70), (150, 150, 160), (235, 120, 0), (205, 220, 245)
EVENT_C = {"person": (235, 120, 0), "smoke": BAD, "person_down": (150, 60, 190)}
_cut = threading.Lock()


class Unavailable(RuntimeError):
    """The [report] extra is not installed."""


def fonts(cache: Path) -> tuple[Path, Path]:
    """The regular and bold weights, cut from the variable font the first time (a few seconds)."""
    cache.mkdir(parents=True, exist_ok=True)
    regular, bold = cache / "NotoSansTC-Regular.ttf", cache / "NotoSansTC-Bold.ttf"
    with _cut:
        if not (regular.exists() and bold.exists()):
            from fontTools.ttLib import TTFont
            from fontTools.varLib import instancer
            for weight, path in ((400, regular), (700, bold)):
                f = TTFont(VARIABLE)
                instancer.instantiateVariableFont(f, {"wght": weight}, inplace=True)
                tmp = path.with_suffix(".part")
                f.save(tmp)
                tmp.replace(path)
    return regular, bold


def _fpdf():
    try:
        from fpdf import FPDF
    except ImportError as e:  # the extra is not installed
        raise Unavailable("pip install 'amr-cockpit[report]'") from e
    return FPDF


# ---------- the map ----------
class MapView:
    """A map's picture cropped to what is drawn on it, with the coordinates turned into its pixels."""

    def __init__(self, m, pts: list[tuple[float, float]], scale: int, pad: float = 1.5):
        src = Image.open(io.BytesIO(m.png)).convert("RGB")
        self.m, self.h = m, src.height
        a = np.array(pts or [(m.origin_x, m.origin_y)], dtype=float).reshape(-1, 2)
        lo, hi = a.min(axis=0) - pad, a.max(axis=0) + pad
        x1, y1 = self._px(lo[0], hi[1])
        x2, y2 = self._px(hi[0], lo[1])
        self.box = (max(0, int(x1)), max(0, int(y1)), min(src.width, int(x2) + 1), min(src.height, int(y2) + 1))
        self.scale = scale
        im = src.crop(self.box)
        im = im.resize((max(1, im.width * scale), max(1, im.height * scale)), Image.NEAREST)
        self.im = Image.blend(im, Image.new("RGB", im.size, (255, 255, 255)), 0.45)

    def _px(self, x: float, y: float) -> tuple[float, float]:
        return ((x - self.m.origin_x) / self.m.resolution, self.h - (y - self.m.origin_y) / self.m.resolution)

    def q(self, x: float, y: float) -> tuple[float, float]:
        u, v = self._px(x, y)
        return ((u - self.box[0]) * self.scale, (v - self.box[1]) * self.scale)


def ramp(f: float) -> tuple[int, int, int]:
    """Early to late: blue, purple, orange."""
    f = min(max(f, 0.0), 1.0)
    stops = [(0.0, (40, 90, 220)), (0.5, (150, 60, 190)), (1.0, (240, 130, 20))]
    for (a, ca), (b, cb) in zip(stops, stops[1:]):
        if f <= b:
            k = (f - a) / (b - a)
            return tuple(int(ca[i] + (cb[i] - ca[i]) * k) for i in range(3))
    return stops[-1][1]


def walk_points(w: P.SentryWalk) -> list[tuple[float, float, float]]:
    """(time, x, y) along a walk: the time spread over the distance (looking round takes time too: an estimate,
    for the colour only)."""
    p = np.array(w.path, dtype=float).reshape(-1, 2)
    if len(p) < 2 or not w.ended:
        return []
    cum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
    tt = w.started + (w.ended - w.started) * (cum / cum[-1] if cum[-1] > 0 else 0)
    return list(zip(tt, p[:, 0], p[:, 1]))


def draw_map(m, sessions: list[P.SentrySession], marks: list[tuple[float, float, str, int]], stops, dock,
             a: float, b: float, font: Path, bold: Path, heat: bool = False) -> Image.Image:
    """Paths coloured by time from `a` to `b` (or, `heat`, redder where walked more often), the patrol's stops by
    name, the dock, and marks: (x, y, label, how often) with label "xN" for a place not reached, "N" an event."""
    pts = [xy for s in sessions for w in s.walks for xy in w.path] + [(x, y) for x, y, _, _ in marks]
    pts += [(x, y) for _, x, y in stops] + ([dock] if dock else [])
    v = MapView(m, pts, scale=4)
    im = v.im
    if heat:
        layer = np.zeros((im.height, im.width), dtype=np.float32)
        for s in sessions:
            for w in s.walks:
                if len(w.path) < 2:
                    continue
                one = Image.new("L", im.size, 0)
                ImageDraw.Draw(one).line([v.q(x, y) for x, y in w.path], fill=255, width=5)
                layer += np.asarray(one, dtype=np.float32) / 255.0
        if layer.max() > 0:
            k = np.clip(np.log1p(layer) / np.log1p(max(1.0, np.percentile(layer[layer > 0], 98))), 0, 1)[..., None]
            rgb = np.asarray(im, dtype=np.float32) * (1 - 0.9 * k) + np.array([200, 30, 30], np.float32) * 0.9 * k
            im = Image.fromarray(rgb.astype(np.uint8))
    d = ImageDraw.Draw(im)
    if not heat:
        span = max(b - a, 1.0)
        for s in sessions:
            for w in s.walks:
                wp = walk_points(w)
                for (t0, xa, ya), (_, xb, yb) in zip(wp, wp[1:]):
                    d.line([v.q(xa, ya), v.q(xb, yb)], fill=ramp((t0 - a) / span), width=3)
    f_small = ImageFont.truetype(str(font), 30 if heat else 26)
    f_bold = ImageFont.truetype(str(bold), 36 if heat else 30)
    for name, x, y in stops:
        u, w_ = v.q(x, y)
        d.rectangle((u - 6, w_ - 6, u + 6, w_ + 6), outline=(60, 60, 70), width=3, fill=(255, 255, 255))
        d.text((u + 10, w_ - 16), name, font=f_small, fill=(60, 60, 70), stroke_width=3, stroke_fill=(255, 255, 255))
    if dock:
        u, w_ = v.q(*dock)
        d.rounded_rectangle((u - 12, w_ - 12, u + 12, w_ + 12), 4, fill=OK)
    for x, y, label, n in marks:
        u, w_ = v.q(x, y)
        if label.startswith("x"):
            r = 11 + (min(n, 30) ** 0.5 * 3 if n > 1 else 0)
            d.line((u - r, w_ - r, u + r, w_ + r), fill=BAD, width=6)
            d.line((u - r, w_ + r, u + r, w_ - r), fill=BAD, width=6)
            d.text((u + r + 4, w_ - 16), label[1:], font=f_bold, fill=BAD, stroke_width=3, stroke_fill=(255, 255, 255))
        else:
            d.ellipse((u - 15, w_ - 15, u + 15, w_ + 15), fill=OWN_C, outline=(255, 255, 255), width=3)
            d.text((u, w_), label, font=f_bold, fill=(255, 255, 255), anchor="mm")
    return im


def spot_map(m, x: float, y: float, stops, bold: Path, r: float = 5.0) -> Image.Image:
    """A small piece of the map round one spot, marked, with the named places in it."""
    v = MapView(m, [(x - r, y - r), (x + r, y + r)], scale=6, pad=0.0)
    d = ImageDraw.Draw(v.im)
    f = ImageFont.truetype(str(bold), 64)
    for name, lx, ly in stops:
        if abs(lx - x) < r and abs(ly - y) < r:
            a, b = v.q(lx, ly)
            d.rectangle((a - 16, b - 16, a + 16, b + 16), outline=(60, 60, 70), width=6, fill=(255, 255, 255))
            d.text((a + 24, b - 36), name, font=f, fill=(60, 60, 70), stroke_width=6, stroke_fill=(255, 255, 255))
    a, b = v.q(x, y)
    d.line((a - 50, b - 50, a + 50, b + 50), fill=BAD, width=18)
    d.line((a - 50, b + 50, a + 50, b - 50), fill=BAD, width=18)
    return v.im


# ---------- the page ----------
def _doc(title: str, period: str, cache: Path):
    FPDF = _fpdf()
    regular, bold = fonts(cache)

    class Doc(FPDF):
        def header(self):
            if self.page_no() == 1:
                return
            self.set_font("tc", "", 8)
            self.set_text_color(*SUB)
            self.cell(0, 5, f"{title}　{period}")
            self.ln(8)

        def footer(self):
            self.set_y(-12)
            self.set_font("tc", "", 8)
            self.set_text_color(*SUB)
            self.cell(0, 5, f"AMR Cockpit　{self.page_no()} / {{nb}}", align="R")

    pdf = Doc(format="A4")
    pdf.add_font("tc", "", str(regular))
    pdf.add_font("tc", "B", str(bold))
    pdf.set_auto_page_break(True, 16)
    pdf.set_margins(16, 16, 16)
    pdf.alias_nb_pages()
    pdf.set_title(f"{title} {period}")
    pdf.add_page()
    pdf.regular, pdf.bold = regular, bold
    return pdf


class Page:
    """Drawing on a report's pages: headings, numbers, tables, pictures and charts."""

    def __init__(self, pdf, t: dict):
        self.pdf, self.t = pdf, t

    @property
    def width(self) -> float:
        return self.pdf.w - self.pdf.l_margin - self.pdf.r_margin

    def title(self, title: str, period: str):
        p = self.pdf
        p.set_font("tc", "B", 18)
        p.set_text_color(*INK)
        p.cell(0, 10, title, new_x="LMARGIN", new_y="NEXT")
        p.set_font("tc", "", 10)
        p.set_text_color(*SUB)
        p.cell(0, 6, f"{period}　·　{self.t['made'].format(at=datetime.now().strftime('%Y/%m/%d %H:%M'))}",
               new_x="LMARGIN", new_y="NEXT")
        p.ln(3)

    def heading(self, text: str, size: float = 11):
        p = self.pdf
        if p.get_y() > p.h - 40:
            p.add_page()
        p.set_font("tc", "B", size)
        p.set_text_color(*INK)
        p.cell(0, 8, text, new_x="LMARGIN", new_y="NEXT")

    def para(self, text: str, size: float = 9, color=INK, h: float = 5):
        p = self.pdf
        p.set_font("tc", "", size)
        p.set_text_color(*color)
        p.multi_cell(0, h, text, align="L", new_x="LMARGIN", new_y="NEXT")

    def tiles(self, items: list[tuple[str, str, str]]):
        p = self.pdf
        w = self.width / len(items)
        y = p.get_y()
        for i, (label, value, note) in enumerate(items):
            x = p.l_margin + i * w
            p.set_draw_color(*LINE)
            p.rect(x + 1, y, w - 2, 22)
            for dy, size, style, color, txt in ((2, 8, "", SUB, label), (7, 15, "B", INK, value), (15.5, 6.5, "", SUB, note)):
                p.set_xy(x + 4, y + dy)
                p.set_font("tc", style, size)
                p.set_text_color(*color)
                p.cell(w - 8, 8 if size > 10 else 4, txt)
        p.set_y(y + 26)

    def table(self, head: list[str], rows: list[list[str]], widths: list[float], size: float = 8.5):
        p = self.pdf
        p.set_font("tc", "B", size)
        p.set_text_color(*SUB)
        p.set_draw_color(*LINE)
        for h_, w in zip(head, widths):
            p.cell(w, 6, h_, border="B")
        p.ln(6)
        p.set_font("tc", "", size)
        p.set_text_color(*INK)
        for r in rows:
            if p.get_y() > p.h - 24:
                p.add_page()
            for c, w in zip(r, widths):
                p.cell(w, 5.6, str(c), border="B")
            p.ln(5.6)
        p.ln(2)

    def image(self, im: Image.Image, x: float, y: float, w: float) -> float:
        buf = io.BytesIO()
        im.save(buf, "PNG" if im.width * im.height < 4e6 else "JPEG")
        h = w * im.height / im.width
        self.pdf.image(buf, x=x, y=y, w=w, h=h)
        return h

    def time_axis(self, x, y, w, a, b):
        p = self.pdf
        p.set_font("tc", "", 7)
        p.set_text_color(*SUB)
        p.set_draw_color(*LINE)
        step = 3600 * max(1, math.ceil((b - a) / 3600 / 12))
        tt = math.ceil(a / 3600) * 3600
        while tt <= b:
            u = x + w * (tt - a) / (b - a)
            p.line(u, y, u, y + 1.2)
            p.set_xy(u - 6, y + 1.2)
            p.cell(12, 3.5, R.hhmm(tt), align="C")
            tt += step

    def lanes(self, x, y, w, a, b, rows) -> float:
        p = self.pdf
        lh = 6.0
        for i, (label, segs) in enumerate(rows):
            yy = y + i * (lh + 1.5)
            p.set_font("tc", "", 8)
            p.set_text_color(*INK)
            p.set_xy(x, yy + 0.5)
            p.cell(24, 5, label)
            p.set_fill_color(245, 245, 248)
            p.rect(x + 24, yy, w - 24, lh, "F")
            for s0, s1, col in segs:
                s0, s1 = max(s0, a), min(s1, b)
                if s1 > s0:
                    p.set_fill_color(*col)
                    p.rect(x + 24 + (w - 24) * (s0 - a) / (b - a), yy, max(0.4, (w - 24) * (s1 - s0) / (b - a)), lh, "F")
        bottom = y + len(rows) * (lh + 1.5)
        self.time_axis(x + 24, bottom, w - 24, a, b)
        return bottom + 6

    def keys(self, x, y, items):
        p = self.pdf
        p.set_font("tc", "", 6.5)
        p.set_text_color(*SUB)
        for name, col in items:
            p.set_fill_color(*col)
            p.rect(x, y + 0.6, 2.4, 2.4, "F")
            p.set_xy(x + 3, y)
            p.cell(40, 3.6, name)
            x += p.get_string_width(name) + 8

    def battery(self, x, y, w, h, a, b, rows, label) -> float:
        p = self.pdf
        p.set_font("tc", "", 8)
        p.set_text_color(*INK)
        p.set_xy(x, y + h / 2 - 2.5)
        p.cell(24, 5, label)
        gx, gw = x + 24, w - 24
        p.set_draw_color(*LINE)
        for lv in (0, 50, 100):
            yy = y + h - h * lv / 100
            p.line(gx, yy, gx + gw, yy)
            p.set_font("tc", "", 6)
            p.set_text_color(*SUB)
            p.set_xy(gx + gw + 0.5, yy - 1.6)
            p.cell(8, 3.2, f"{lv}%")
        p.set_draw_color(*OK)
        p.set_line_width(0.5)
        prev = None
        for r in rows:
            if not (r.get("up") and r.get("battery")):
                prev = None
                continue
            pt = (gx + gw * (r["t"] - a) / (b - a), y + h - h * r["battery"] / 100)
            if prev and pt[0] - prev[0] < 3:
                p.line(*prev, *pt)
            prev = pt
        p.set_line_width(0.2)
        self.time_axis(gx, y + h, gw, a, b)
        return y + h + 6

    def _day_labels(self, x, y, bw, days):
        p = self.pdf
        p.set_font("tc", "", 6)
        p.set_text_color(*SUB)
        n = len(days)
        every = max(1, round(n / 5))
        for i, d in enumerate(days):
            if i % every == 0 or (i == n - 1 and i % every > every / 2):
                p.set_xy(x + i * bw - 4, y)
                p.cell(bw + 8, 3, f"{d:%m/%d}", align="C")

    def _chart_head(self, x, y, w, label, series):
        p = self.pdf
        p.set_font("tc", "B", 8.5)
        p.set_text_color(*INK)
        p.set_xy(x, y)
        p.cell(w, 4.5, label)
        lx = x + w
        p.set_font("tc", "", 6.5)
        for name, col in reversed(series):
            tw = p.get_string_width(name) + 5
            lx -= tw
            p.set_fill_color(*col)
            p.rect(lx, y + 1.3, 2.2, 2.2, "F")
            p.set_text_color(*SUB)
            p.set_xy(lx + 2.6, y)
            p.cell(tw - 2.6, 4.5, name)

    def bars(self, x, y, w, h, label, days, series, unit="", top=None) -> float:
        """Stacked bars, one a day: series = [(name, colour, [value a day])]."""
        p = self.pdf
        n = len(days)
        tot = [sum(s[2][i] for s in series) for i in range(n)]
        top = top or max(tot + [1])
        self._chart_head(x, y, w, label, [(s[0], s[1]) for s in series])
        gy, bw = y + 6, w / max(n, 1)
        p.set_draw_color(*LINE)
        p.line(x, gy + h, x + w, gy + h)
        for i in range(n):
            acc = 0.0
            for _, col, vals in series:
                if vals[i] <= 0:
                    continue
                hh = h * vals[i] / top
                p.set_fill_color(*col)
                p.rect(x + i * bw + bw * 0.15, gy + h - h * acc / top - hh, bw * 0.7, hh, "F")
                acc += vals[i]
        self._day_labels(x, gy + h + 0.5, bw, days)
        p.set_font("tc", "", 6)
        p.set_text_color(*SUB)
        p.set_xy(x - 11, gy - 1.5)
        p.cell(10, 3, f"{top:g}{unit}", align="R")
        return gy + h + 5

    def line_chart(self, x, y, w, h, label, days, vals, lo=0.8, hi=1.0) -> float:
        p = self.pdf
        self._chart_head(x, y, w, label, [])
        gy, n = y + 6, len(days)
        bw = w / max(n, 1)
        p.set_draw_color(*LINE)
        for lv in (lo, hi):
            yy = gy + h - h * (lv - lo) / (hi - lo)
            p.line(x, yy, x + w, yy)
            p.set_font("tc", "", 6)
            p.set_text_color(*SUB)
            p.set_xy(x - 11, yy - 1.5)
            p.cell(10, 3, f"{lv * 100:.0f}%", align="R")
        p.set_draw_color(*ACC)
        p.set_fill_color(*ACC)
        p.set_line_width(0.5)
        prev = None
        for i, v in enumerate(vals):
            if v is None:
                prev = None
                continue
            pt = (x + (i + 0.5) * bw, gy + h - h * (min(max(v, lo), hi) - lo) / (hi - lo))
            if prev:
                p.line(*prev, *pt)
            p.ellipse(pt[0] - 0.6, pt[1] - 0.6, 1.2, 1.2, "F")
            prev = pt
        p.set_line_width(0.2)
        self._day_labels(x, gy + h + 0.5, bw, days)
        return gy + h + 5

    def ramp_key(self, x, y, w, left, right):
        p = self.pdf
        n = 40
        for i in range(n):
            p.set_fill_color(*ramp(i / (n - 1)))
            p.rect(x + w * i / n, y, w / n + 0.05, 2.2, "F")
        p.set_font("tc", "", 6.5)
        p.set_text_color(*SUB)
        p.set_xy(x, y + 2.4)
        p.cell(w / 2, 3, left)
        p.set_xy(x + w / 2, y + 2.4)
        p.cell(w / 2, 3, right, align="R")

    def small(self, x, y, w, text):
        p = self.pdf
        p.set_font("tc", "", 6.5)
        p.set_text_color(*SUB)
        p.set_xy(x, y)
        p.multi_cell(w, 3.4, text, align="L")

    def event(self, x, w, ev_photo: Image.Image | None, head: str, body: str, photo_w: float = 50):
        p = self.pdf
        if p.get_y() > p.h - 50:
            p.add_page()
        y = p.get_y()
        hh = self.image(ev_photo, x, y, photo_w) if ev_photo else 0
        p.set_xy(x + (photo_w + 4 if ev_photo else 0), y)
        p.set_font("tc", "B", 9.5)
        p.set_text_color(*INK)
        p.cell(0, 5.5, head, new_x="LEFT", new_y="NEXT")
        p.set_font("tc", "", 8.5)
        p.multi_cell(w - (photo_w + 4 if ev_photo else 0), 4.5, body, align="L")
        p.set_y(max(p.get_y(), y + hh) + 3)

    def methods(self, keys: list[str]):
        self.heading(self.t["method"], 11)
        self.para("\n".join(self.t["methods"][k] for k in keys), 8, SUB, 4.4)


def _photo(path: Path | None, width: int = 720) -> Image.Image | None:
    if path is None or not path.exists():
        return None
    try:
        im = Image.open(path).convert("RGB")
    except OSError:
        return None
    im.thumbnail((width, width))
    return im


# ---------- the three reports ----------
class Context:
    """What drawing needs beyond the numbers: the map, named places, the dock, photos, where to cache the font."""

    def __init__(self, map_of, stops_of, dock_of, sentry_photo, run_photo, cache: Path, where_of, why):
        self.map_of, self.stops_of, self.dock_of = map_of, stops_of, dock_of  # map_id -> MapData / [(name,x,y)] / (x,y)
        self.sentry_photo, self.run_photo = sentry_photo, run_photo  # (id, name) -> Path | None
        self.cache, self.where_of = cache, where_of  # where_of(map_id) -> Where
        self.why = why  # a reason's code -> words


def night_pdf(n: R.Night, ctx: Context, lang: str) -> bytes:
    t = R.text(lang)
    period = f"{datetime.fromtimestamp(n.since):%Y/%m/%d %H:%M} {t['to']} {datetime.fromtimestamp(n.until):%m/%d %H:%M}"
    pdf = _doc(t["night"], period, ctx.cache)
    pg = Page(pdf, t)
    pg.title(t["night"], period)
    map_id = next((s.map_id for s in n.sessions if s.map_id), None)
    where = ctx.where_of(map_id)
    tl = t["tile"]
    told = sum(1 for _, e in n.events if e.told)
    pg.tiles([
        (tl["coverage"], R.pct(n.seen / n.points if n.points else None), t["seen_of"].format(seen=n.seen, points=n.points)),
        (tl["out"], R.pct(n.walking_s / n.span_s if n.span_s else None), t["walked"].format(t=R.minutes(n.walking_s, t), n=n.walks)),
        (tl["unseen"], R.minutes(n.unseen_s, t) if n.unseen_s else "—", where(*n.unseen_at) if n.unseen_at else ""),
        (tl["events"], t["count"].format(n=len(n.events)), t["told"].format(n=told)),
        (tl["unreached"], t["places"].format(n=len(n.unreached)), t["home_failed"].format(n=len(n.home_failed))),
    ])
    y0 = pdf.get_y()
    x_right = pdf.l_margin
    m = ctx.map_of(map_id) if map_id else None
    mh = 0.0
    if m is not None:
        marks = [(x, y, f"x{i + 1}", 1) for i, (x, y) in enumerate(n.unreached)]
        marks += [(e.x, e.y, str(i + 1), 1) for i, (_, e) in enumerate(n.events) if e.x is not None]
        im = draw_map(m, n.sessions, marks, ctx.stops_of(map_id), ctx.dock_of(map_id), n.since, n.until,
                      pdf.regular, pdf.bold)
        mw = min(74.0, 128.0 * im.width / im.height)
        mh = pg.image(im, pdf.l_margin, y0, mw)
        pg.ramp_key(pdf.l_margin, y0 + mh + 2, mw, t["ramp"][0].format(a=R.hhmm(n.since)), t["ramp"][1].format(b=R.hhmm(n.until)))
        pg.small(pdf.l_margin, y0 + mh + 8, mw, t["map_keys"])
        x_right = pdf.l_margin + mw + 8
        mh += 14
    w = pdf.w - pdf.r_margin - x_right
    pdf.set_left_margin(x_right)
    pdf.set_xy(x_right, y0)
    pg.heading(t["attention"])
    if not n.events:
        pg.para(t["quiet"], color=OK)
    for i, (s, e) in enumerate(n.events):
        x, y = (e.x, e.y) if e.x is not None else (e.from_x, e.from_y)
        img = _photo(ctx.sentry_photo(s.id, e.photo)) if e.photo else None
        pg.event(x_right, w, img, f"{i + 1}　{R.hhmm(e.at)}　{t['kind'][e.kind]}",
                 f"{where(x, y)}\n{e.note or t['no_note']}\n{R.event_verdict(s, e, n.incidents, t)}")
    for i, (x, y) in enumerate(n.unreached):
        pg.para(f"×{i + 1}　{t['unreached_at'].format(where=where(x, y))}", 9.5, BAD)
    if n.home_failed:
        pg.para(t["home_failed_at"].format(n=len(n.home_failed), at="、".join(R.hhmm(h) for h in n.home_failed)), 9.5, BAD)
    pdf.ln(2)
    pg.heading(t["timeline"])
    for at, line in R.night_lines(n, t):
        pg.para(f"{R.hhmm(at)}　{line}", 8.5, h=4.6)
    pdf.set_left_margin(16)
    pdf.set_y(max(pdf.get_y(), y0 + mh) + 2)

    if pdf.get_y() > pdf.h - 75:
        pdf.add_page()
    pg.heading(t["how"])
    ln, kt = t["lanes"], t["keys"]
    walk = [(w_.started, w_.ended or w_.started, WALK_C) for s in n.sessions for w_ in s.walks]
    rest = [(s.started, s.ended or n.until, REST_C) for s in n.sessions]
    pause = [(p.at, p.until or p.at, PAUSE_C) for s in n.sessions for p in s.pauses]
    patrol = [(r.started, r.ended or r.started, PATROL_C) for r in n.runs]
    own = [(a, b, OWN_C) for a, b in n.own]
    yy = pg.lanes(pdf.l_margin, pdf.get_y() + 1, pg.width, n.since, n.until,
                  [(ln["sentry"], rest + walk), (ln["patrol"], patrol), (ln["pause"], pause), (ln["own"], own)])
    pg.keys(pdf.l_margin + 24, yy, [(kt["walk"], WALK_C), (kt["rest"], REST_C), (kt["patrol"], PATROL_C),
                                    (kt["pause"], PAUSE_C), (kt["own"], OWN_C)])
    pdf.set_y(pg.battery(pdf.l_margin, yy + 6, pg.width, 16, n.since, n.until, n.rows, ln["battery"]))

    pdf.add_page()
    pg.heading(t["walks"], 12)
    rows = [[R.hhmm(w_.started), R.hhmm(w_.ended) if w_.ended else "—", R.minutes((w_.ended or w_.started) - w_.started, t),
             f"{w_.distance:.0f} m", str(w_.points), t["walk_why"].get(w_.why, w_.why)]
            for s in n.sessions for w_ in s.walks]
    pg.table(t["walk_head"], rows, [24, 24, 30, 26, 30, 44])
    pg.heading(t["areas"], 12)
    areas = [a for s in n.sessions for a in s.areas]
    pg.para("\n".join(t["area_line"].format(name=a.name, every=a.every_min, late=a.late, worst=a.worst_min) for a in areas)
            if areas else t["no_areas"])
    pg.methods(["coverage", "out", "unseen", "night", "false", "where"])
    return bytes(pdf.output())


def period_pdf(p: R.Period, ctx: Context, lang: str, restarts) -> bytes:
    t = R.text(lang)
    period = f"{p.first:%Y/%m/%d} {t['to']} {p.last:%Y/%m/%d}{t['days'].format(n=len(p.days))}"
    pdf = _doc(t["period"], period, ctx.cache)
    pg = Page(pdf, t)
    pg.title(t["period"], period)
    tl = t["tile"]
    marked = sum(1 for _, e in p.events if e.standing)
    inc = R.incident_stats(p.incidents)
    cov = [s.seen / s.points for s in p.sessions if s.points and s.ended and s.walks]
    nights = sorted({R.night_of(s.started) for s in p.sessions})
    pg.tiles([
        (tl["availability"], R.pct(p.avail.share), t["reachable"]),
        (tl["completion"], R.pct(p.done / len(p.scheduled) if p.scheduled else None), t["of_runs"].format(a=p.done, b=len(p.scheduled))),
        (tl["stops"], R.pct(p.reached / p.stops if p.stops else None), t["of_stops"].format(a=p.reached, b=p.stops)),
        (tl["sentry"], t["nights"].format(n=len(nights)), t["avg_cov"].format(p=R.pct(sum(cov) / len(cov) if cov else None))),
        (tl["events"], t["count"].format(n=len(p.events)),
         t["false_rate"].format(p=R.pct(inc.false_share)) if inc.closed else t["marked"].format(n=marked)),
    ])
    days = R.per_day(p, restarts)
    top = p.unreached[:6]
    map_id = next((s.map_id for s in reversed(p.sessions) if s.map_id), None) or \
        next((r.map_id for r in reversed(p.scheduled) if r.map_id), None)
    m = ctx.map_of(map_id) if map_id else None
    y0 = pdf.get_y()
    x = pdf.l_margin
    mh = 0.0
    if m is not None:
        sessions = [s for s in p.sessions if s.map_id == map_id]
        marks = [(xy[0], xy[1], f"x{i + 1}", n) for i, (_, n, xy) in enumerate(top)]
        im = draw_map(m, sessions, marks, ctx.stops_of(map_id), ctx.dock_of(map_id), p.since, p.until,
                      pdf.regular, pdf.bold, heat=True)
        mw = min(82.0, 150.0 * im.width / im.height)
        mh = pg.image(im, pdf.l_margin, y0, mw)
        pg.small(pdf.l_margin, y0 + mh + 1.5, mw, t["heat_keys"])
        x = pdf.l_margin + mw + 12
        mh += 14
    w = pdf.w - pdf.r_margin - x
    se, ch = t["series"], t["charts"]
    dl = [d["date"] for d in days]
    yy = pg.bars(x, y0, w, 18, ch["patrols"], dl, [
        (se["completed"], OK, [d["completed"] for d in days]),
        (se["incomplete"], (150, 200, 160), [d["incomplete"] for d in days]),
        (se["bad"], BAD, [d["not_completed"] for d in days])])
    yy = pg.line_chart(x, yy + 3, w, 18, ch["availability"], dl, [d["availability"] for d in days])
    yy = pg.bars(x, yy + 3, w, 18, ch["events"], dl, [(se[k], EVENT_C[k], [d["events"][k] for d in days])
                                                      for k in ("person", "smoke", "person_down")], unit=t["unit_events"])
    wk = [d["walking_h"] for d in days]
    yy = pg.bars(x, yy + 3, w, 18, ch["walking"], dl, [(se["walk"], WALK_C, wk)], unit=t["unit_hours"],
                 top=math.ceil(max(wk + [1])))
    pdf.set_y(max(yy, y0 + mh) + 2)
    if top:
        pg.heading(t["unreached_list"])
        stops = ctx.stops_of(map_id) if map_id else []
        size = 24.0
        for i in range(0, len(top), 2):
            if pdf.get_y() > pdf.h - 16 - size:
                pdf.add_page()
            y = pdf.get_y()
            for j, (name, n, (sx, sy)) in enumerate(top[i:i + 2]):
                x0 = pdf.l_margin + j * 90
                if m is not None:
                    pg.image(spot_map(m, sx, sy, stops, pdf.bold), x0, y, size)
                pdf.set_xy(x0 + size + 3, y + 2)
                pdf.set_font("tc", "B", 10)
                pdf.set_text_color(*BAD)
                pdf.cell(60, 5, f"×{i + j + 1}　{t['times'].format(n=n)}")
                pdf.set_xy(x0 + size + 3, y + 8)
                pdf.set_font("tc", "", 8.5)
                pdf.set_text_color(*INK)
                pdf.multi_cell(90 - size - 6, 4.4, name, align="L")
            pdf.set_y(y + size + 3)

    pdf.add_page()
    pg.heading(t["patrols"], 12)
    out = {k: sum(1 for r in p.scheduled if r.outcome == k) for k in ("completed", "incomplete", "aborted", "skipped", "missed")}
    pg.table(t["result_head"], [[t["patrol_out"][k], str(v), R.pct(v / len(p.scheduled))] for k, v in out.items() if v],
             [70, 30, 30])
    reasons: dict[str, int] = {}
    for r in p.scheduled:
        if r.outcome in ("skipped", "missed", "aborted"):
            k = r.reason.code if r.reason else "-"
            reasons[k] = reasons.get(k, 0) + 1
    if reasons:
        pg.para(t["why_not"].format(list="、".join(f"{ctx.why(k)} {v}" for k, v in sorted(reasons.items(), key=lambda kv: -kv[1]))), 8.5, SUB)
    pg.para(t["manual"].format(n=len(p.manual)), 8.5, SUB)
    pdf.ln(2)
    pg.heading(t["sentry"], 12)
    walking = sum(((w_.ended or w_.started) - w_.started) for s in p.sessions for w_ in s.walks)
    span = sum(((s.ended or s.started) - s.started) for s in p.sessions)
    ends: dict[str, int] = {}
    for s in p.sessions:
        ends[s.outcome] = ends.get(s.outcome, 0) + 1
    pg.para(t["sentry_line"].format(nights=len(nights), n=len(p.sessions), walk=R.minutes(walking, t),
                                    out=R.pct(walking / span if span else None),
                                    list="、".join(f"{t['sentry_out'].get(k, k)} {v}" for k, v in ends.items())))
    kinds: dict[str, int] = {}
    for _, e in p.events:
        kinds[e.kind] = kinds.get(e.kind, 0) + 1
    pg.para(t["kinds_line"].format(list="、".join(f"{t['kind'][k]} {v}" for k, v in kinds.items()) or t["none"]))
    pg.para(t["false_line"].format(a=marked, b=len(p.events) - marked))
    if inc.n:
        pdf.ln(2)
        pg.heading(t["incidents_head"], 12)
        pg.para(t["incidents_line"].format(n=inc.n, closed=inc.closed, real=inc.real, false_alarm=inc.false_alarm,
                                           fixed=inc.fixed, open=inc.n - inc.closed, late=inc.late,
                                           take=R.minutes(inc.take_s, t) if inc.take_s is not None else "—",
                                           close=R.minutes(inc.close_s, t) if inc.close_s is not None else "—"))
    pdf.ln(2)
    pg.heading(t["health"], 12)
    av = p.avail
    off = max(0, round((p.until - p.since) / 60 - av.samples))
    restarts_line = t["restarts_line"].format(a=restarts[0], b=restarts[1], n=f"{av.counted:,}") if restarts else ""
    pg.para(t["health_line"].format(samples=f"{av.samples:,}", off=f"{off:,}", restarts=restarts_line, up=f"{av.up:,}",
                                    ok=f"{av.ok:,}", battery="—" if av.battery_min is None else f"{av.battery_min}%"))
    if p.errors:
        pg.para(t["errors_line"].format(list="、".join(
            t["error"].format(text=(e.texts.get(lang) or e.texts.get("en") or str(e.code)), n=e.times) for e in p.errors[:3])), 8.5, SUB)

    pdf.add_page()
    recent = [(s, e) for s, e in sorted(p.events, key=lambda se: -se[1].at) if e.photo][:6]
    if recent:
        pg.heading(t["recent"].format(n=len(recent)), 12)
        for s, e in recent:
            where = ctx.where_of(s.map_id)
            x_, y_ = (e.x, e.y) if e.x is not None else (e.from_x, e.from_y)
            pg.event(pdf.l_margin, pg.width, _photo(ctx.sentry_photo(s.id, e.photo)),
                     f"{datetime.fromtimestamp(e.at):%m/%d %H:%M}　{t['kind'][e.kind]}",
                     f"{where(x_, y_)}\n{e.note}\n{R.event_verdict(s, e, p.incidents, t)}", photo_w=55)
    pg.heading(t["stretches"], 12)
    pg.table(t["stretch_head"], [[f"{datetime.fromtimestamp(s.started):%m/%d %H:%M}",
                                  f"{datetime.fromtimestamp(s.ended):%m/%d %H:%M}" if s.ended else "—",
                                  t["sentry_out"].get(s.outcome, s.outcome), f"{s.seen}/{s.points}", str(len(s.events)),
                                  str(len(s.unreachable))] for s in p.sessions], [30, 30, 40, 26, 22, 30])
    pg.methods(["availability", "completion", "stops", "coverage", "out", "nights", "false", "incidents", "where"])
    return bytes(pdf.output())


def run_pdf(r: P.PatrolRun, ctx: Context, lang: str) -> bytes:
    t = R.text(lang)
    end = f"{datetime.fromtimestamp(r.ended):%H:%M}" if r.ended else "—"
    period = f"{datetime.fromtimestamp(r.started):%Y/%m/%d %H:%M} {t['to']} {end}"
    pdf = _doc(t["run"], period, ctx.cache)
    pg = Page(pdf, t)
    pg.title(f"{t['run']}：{r.name}" if lang != "en" else f"{t['run']}: {r.name}", period)
    tl = t["tile"]
    reached = sum(1 for s in r.stops if s.state == "reached")
    pg.tiles([
        (tl["outcome"], t["patrol_out"].get(r.outcome, r.outcome), t["trigger"][r.trigger]),
        (tl["stops"], R.pct(reached / len(r.stops) if r.stops else None), t["of_stops"].format(a=reached, b=len(r.stops))),
        (tl["distance"], f"{r.distance:.0f} m", ""),
        (tl["time"], R.minutes((r.ended or r.started) - r.started, t), ""),
    ])
    where = ctx.where_of(r.map_id)
    pg.table(t["stops_head"], [[s.name, t["stop_state"].get(s.state, s.state), R.hhmm(s.at) if s.at else "—",
                                ctx.why(s.reason.code) if s.reason else ""] for s in r.stops], [50, 26, 20, 82])
    if r.findings:
        pg.heading(t["findings"])
        for f in r.findings:
            pg.para(f"{t['finding'].get(f.kind, f.kind)}：{where(f.x, f.y)}" if lang != "en"
                    else f"{t['finding'].get(f.kind, f.kind)}: {where(f.x, f.y)}", 9)
    if r.compared:
        pg.heading(t["changes"])
        new = sum(1 for c in r.changes if c.kind == "new")
        pg.para(t["changes_line"].format(n=r.compared, a=new, b=len(r.changes) - new), 9)
    pg.heading(t["photos"])
    for s in r.stops:
        for name in s.photos[:1]:
            pg.event(pdf.l_margin, pg.width, _photo(ctx.run_photo(r.id, name)), s.name, s.note or "", photo_w=60)
    pg.methods(["where"])
    return bytes(pdf.output())
