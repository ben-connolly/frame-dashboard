#!/usr/bin/env python3
"""Morning summary for a Samsung Frame TV.

Draws a 4K picture (weather, today's events, the next 7 days, one colour per calendar),
wakes the Frame, uploads the picture to Art Mode and shows it.

Usage:
  python3 frame_morning.py                 # full run: draw, wake TV, upload, show
  python3 frame_morning.py --render out.jpg [--demo]   # just draw a picture
  python3 frame_morning.py --pair          # wake the TV and pair (accept the prompt on the TV)
  python3 frame_morning.py --no-wake       # draw + upload, don't send wake packet
"""
import argparse
import datetime as dt
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("FM_DATA", HERE)  # add-on: /data (persistent)
sys.path.insert(0, os.path.join(HERE, "lib"))  # pure-python deps installed by setup.sh

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

LOG_PATH = os.path.join(DATA, "last_run.log")


def log(msg):
    line = f"{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    try:
        with open(LOG_PATH, "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


# --------------------------------------------------------------------------
# Data: weather + calendars
# --------------------------------------------------------------------------
WMO_TEXT = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Fog", 51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    56: "Freezing drizzle", 57: "Freezing drizzle", 61: "Light rain", 63: "Rain",
    65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain", 71: "Light snow",
    73: "Snow", 75: "Heavy snow", 77: "Snow grains", 80: "Showers", 81: "Showers",
    82: "Heavy showers", 85: "Snow showers", 86: "Snow showers", 95: "Thunderstorm",
    96: "Thunderstorm", 99: "Thunderstorm",
}


def mix(a, b, t):
    """Blend colour a toward colour b by fraction t."""
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def fmt_mm(v):
    v = float(v or 0)
    if v < 0.05:
        return "0 mm"
    return f"{v:.1f} mm" if v < 10 else f"{v:.0f} mm"


def wmo_kind(code):
    if code == 0:
        return "sun"
    if code in (1, 2):
        return "partly"
    if code == 3:
        return "cloud"
    if code in (45, 48):
        return "fog"
    if code in (95, 96, 99):
        return "storm"
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82):
        return "rain"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    return "cloud"


def fetch_json(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "frame-morning/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_weather(cfg):
    q = urllib.parse.urlencode({
        "latitude": cfg["latitude"], "longitude": cfg["longitude"],
        "current": "temperature_2m,apparent_temperature,weather_code",
        "hourly": "weather_code,temperature_2m,precipitation",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                 "precipitation_sum,sunrise,sunset",
        "timezone": cfg["timezone"], "forecast_days": 8,
    })
    j = fetch_json("https://api.open-meteo.com/v1/forecast?" + q)
    d = j["daily"]
    days = []
    for i, day in enumerate(d["time"]):
        days.append({
            "date": dt.date.fromisoformat(day), "code": int(d["weather_code"][i]),
            "hi": d["temperature_2m_max"][i], "lo": d["temperature_2m_min"][i],
            "rain": d["precipitation_sum"][i] or 0,
            "sunrise": d["sunrise"][i][11:16], "sunset": d["sunset"][i][11:16],
        })
    # today's daytime slots: 7am, 9am ... 7pm (rain = mm over the slot's two hours)
    hh = j.get("hourly", {})
    hours = []
    try:
        t0 = days[0]["date"].isoformat()
        idx = {t: i for i, t in enumerate(hh["time"])}
        for h in range(7, 20, 2):
            i = idx.get(f"{t0}T{h:02d}:00")
            if i is None:
                continue
            span = [hh["precipitation"][k] or 0 for k in (i, i + 1)]
            hours.append({"hour": h, "code": int(hh["weather_code"][i]),
                          "temp": hh["temperature_2m"][i], "rain": sum(span)})
    except Exception as e:
        log(f"hourly weather unavailable: {e!r}")
    return {"now": {"temp": j["current"]["temperature_2m"],
                    "feels": j["current"]["apparent_temperature"],
                    "code": int(j["current"]["weather_code"])},
            "days": days, "hours": hours}


def _fetch_ics(url):
    req = urllib.request.Request(url, headers={"User-Agent": "frame-morning/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


MAX_CALENDARS = 5
# Used for a calendar whose colour is left blank (by position).
DEFAULT_CAL_COLORS = ["#eeb2a6", "#96c8b4", "#f0cc80", "#b9a9d6", "#e2aa92"]


def calendar_color(c, index):
    """RGB for a calendar: its own colour setting, else (old 'birthdays' kind) pink, else by position."""
    h = str(c.get("color") or "").strip()
    if not re.fullmatch(r"#?[0-9a-fA-F]{6}", h):
        h = DEFAULT_CAL_COLORS[0] if c.get("kind") == "birthdays" else DEFAULT_CAL_COLORS[index % 5]
    return _rgb(h)


def fetch_events(cfg, today):
    """Return {date: [event dicts]} for today .. today+7."""
    import icalendar
    import recurring_ical_events

    tz = ZoneInfo(cfg["timezone"])
    start = dt.datetime.combine(today, dt.time(0, 0), tz)
    end = start + dt.timedelta(days=8)
    out = {today + dt.timedelta(days=i): [] for i in range(8)}
    cals = [c for c in cfg.get("calendars", []) if c.get("url") and "PASTE" not in c["url"]]
    if len(cals) > MAX_CALENDARS:
        log(f"note: {len(cals)} calendars configured; only the first {MAX_CALENDARS} are used.")
    for ci, c in enumerate(cals[:MAX_CALENDARS]):
        color = calendar_color(c, ci)
        try:
            cal = icalendar.Calendar.from_ical(_fetch_ics(c["url"]))
            comps = recurring_ical_events.of(cal).between(start, end)
        except Exception as e:  # keep going if one calendar fails
            log(f"calendar '{c.get('name')}' failed: {e!r}")
            continue
        for ev in comps:
            if str(ev.get("STATUS", "")).upper() == "CANCELLED":
                continue
            s = ev.get("DTSTART").dt
            e = ev.get("DTEND").dt if ev.get("DTEND") else None
            title = str(ev.get("SUMMARY", "(no title)")).strip()
            item = {"title": title, "cal": c.get("name", ""), "ci": ci, "color": color}
            if isinstance(s, dt.datetime):
                s = s.astimezone(tz)
                item.update(all_day=False, time=s)
                day = s.date()
                if day in out:
                    out[day].append(item)
            else:  # all-day (date)
                last = (e - dt.timedelta(days=1)) if isinstance(e, dt.date) and e else s
                d = s
                while d <= last:
                    if d in out:
                        out[d].append(dict(item, all_day=True, time=None))
                    d += dt.timedelta(days=1)
    for day, items in out.items():
        items.sort(key=lambda x: (
            not x["all_day"],
            x["ci"] if x["all_day"] else 0,
            x["time"].timestamp() if x["time"] else 0,
            x["title"].lower()))
    return out


# --------------------------------------------------------------------------
# Drawing
# --------------------------------------------------------------------------
# Palette taken from the bedroom. The Frame crushes dark colours (a dark green background
# comes out nearly black), so the colours below are deliberately lighter than the real wall
# colour: on the TV the background lands on the wall's own green (about 38, 47, 40).
BG_TOP, BG_BOT = (29, 45, 37), (33, 50, 41)           # wall green (as displayed by the Frame)
TXT, DIM, FAINT = (246, 239, 229), (192, 200, 186), (118, 138, 124)  # cream / sage / muted sage
AMBER, BLUE, CARD = (226, 170, 146), (150, 200, 180), (42, 62, 51)  # dusty salmon / sage-teal / panel
SUN = (240, 204, 128)                                 # warm wool yellow for sun + lightning
CLOUD = (228, 222, 210)                               # cream cloud
TODAY_BORDER = (148, 124, 116)                        # subtle outline round today


THEME_DEFAULTS = {
    "background": "#1d2d25", "panel": "#2a3e33", "text": "#f6efe5", "text_secondary": "#c0c8ba",
    "text_faint": "#768a7c", "accent": "#e2aa92", "today_border": "#947c74",
    "sun": "#f0cc80", "cloud": "#e4ded2", "rain": "#96c8b4",
}


def _rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def apply_theme(t):
    """Set the drawing colours from {name: '#rrggbb'}. Missing names use the defaults."""
    c = {k: _rgb(t.get(k) or v) for k, v in THEME_DEFAULTS.items()}
    g = globals()
    g["BG_TOP"] = c["background"]
    g["BG_BOT"] = tuple(min(255, a + d) for a, d in zip(c["background"], (4, 5, 4)))
    g["CARD"], g["TXT"], g["DIM"], g["FAINT"] = c["panel"], c["text"], c["text_secondary"], c["text_faint"]
    g["AMBER"], g["TODAY_BORDER"] = c["accent"], c["today_border"]
    g["SUN"], g["CLOUD"], g["BLUE"] = c["sun"], c["cloud"], c["rain"]


def find_font(weight):
    names = {"regular": "Roboto-Regular.ttf", "medium": "Roboto-Medium.ttf",
             "bold": "Roboto-Bold.ttf", "light": "Roboto-Light.ttf"}
    fn = names[weight]
    cands = [os.path.join(HERE, "lib", "font_roboto", "files", fn)]
    try:
        import font_roboto
        cands.append(os.path.join(os.path.dirname(font_roboto.__file__), "files", fn))
    except ImportError:
        pass
    cands += ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "/usr/share/fonts/dejavu/DejaVuSans.ttf", "/usr/share/fonts/TTF/DejaVuSans.ttf"]
    for p in cands:
        if os.path.exists(p):
            return p
    return None


class Canvas:
    """Draws in 1920x1080 design units, scaled to the real pixel size."""

    def __init__(self, w, h):
        self.k = w / 1920.0
        self.img = Image.new("RGB", (w, h))
        px = ImageDraw.Draw(self.img)
        for y in range(h):  # vertical gradient
            t = y / (h - 1)
            px.line([(0, y), (w, y)], fill=tuple(int(BG_TOP[i] + (BG_BOT[i] - BG_TOP[i]) * t) for i in range(3)))
        self.d = ImageDraw.Draw(self.img)
        self._fonts = {}

    def S(self, v):
        return int(round(v * self.k))

    def font(self, size, weight="regular"):
        key = (size, weight)
        if key not in self._fonts:
            p = find_font(weight)
            self._fonts[key] = ImageFont.truetype(p, self.S(size)) if p else ImageFont.load_default()
        return self._fonts[key]

    def text(self, x, y, s, size, fill=None, weight="regular", anchor="la"):
        fill = TXT if fill is None else fill
        self.d.text((self.S(x), self.S(y)), s, font=self.font(size, weight), fill=fill, anchor=anchor)

    def text_ink(self, cx, y, s, size, fill=None, weight="regular"):
        """Draw s so the ink of its glyphs (not the font's advance box) is centred on cx."""
        fill = TXT if fill is None else fill
        f = self.font(size, weight)
        l, _, r, _ = f.getbbox(s, anchor="la")
        self.d.text((self.S(cx) - (l + r) / 2, self.S(y)), s, font=f, fill=fill, anchor="la")

    def temp_centered(self, cx, y, value, size, fill=None, weight="medium"):
        """Temperature with the digits centred on cx; the degree sign hangs off to the right."""
        fill = TXT if fill is None else fill
        self.text_ink(cx, y, str(value), size, fill, weight)
        f = self.font(size, weight)
        l, _, r, _ = f.getbbox(str(value), anchor="la")
        x_end = self.S(cx) + (r - l) / 2
        self.d.text((x_end + self.S(size * 0.04), self.S(y)), "\u00b0", font=f, fill=fill, anchor="la")

    def width(self, s, size, weight="regular"):
        return self.font(size, weight).getlength(s) / self.k

    def fit(self, s, size, maxw, weight="regular"):
        if self.width(s, size, weight) <= maxw:
            return s
        while s and self.width(s + "…", size, weight) > maxw:
            s = s[:-1]
        return s.rstrip() + "…"

    def wrap(self, s, size, maxw, weight="regular", max_lines=3):
        """Split s into lines no wider than maxw (design units); the last line ends with an
        ellipsis if the text does not fit in max_lines."""
        words, lines, cur = s.split(), [], ""
        for w in words:
            trial = (cur + " " + w).strip()
            if self.width(trial, size, weight) <= maxw or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        out = []
        for ln in lines:  # break any single word that is still too wide
            while self.width(ln, size, weight) > maxw and len(ln) > 1:
                k = len(ln)
                while k > 1 and self.width(ln[:k], size, weight) > maxw:
                    k -= 1
                out.append(ln[:k])
                ln = ln[k:]
            out.append(ln)
        if len(out) > max_lines:
            out = out[:max_lines]
            out[-1] = self.fit(out[-1] + " \u2026", size, maxw, weight) if self.width(out[-1] + "\u2026", size, weight) > maxw else out[-1].rstrip() + "\u2026"
        return out

    def card(self, x, y, w, h, fill=None, r=22, outline=None, outline_w=4):
        fill = CARD if fill is None else fill
        self.d.rounded_rectangle([self.S(x), self.S(y), self.S(x + w), self.S(y + h)],
                                 radius=self.S(r), fill=fill,
                                 outline=outline, width=self.S(outline_w) if outline else 0)

    def paste_icon(self, kind, cx, cy, size):
        ic = make_icon(kind, self.S(size))
        self.img.paste(ic, (self.S(cx) - ic.width // 2, self.S(cy) - ic.height // 2), ic)


def make_icon(kind, px):
    """Weather glyph, drawn 4x and shrunk for smooth edges."""
    n = px * 4
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    cloud_col = CLOUD + (255,)

    def sun(cx, cy, r, rays=True):
        if rays:
            import math
            for i in range(8):
                a = i * math.pi / 4
                d.line([(cx + math.cos(a) * r * 1.35, cy + math.sin(a) * r * 1.35),
                        (cx + math.cos(a) * r * 1.8, cy + math.sin(a) * r * 1.8)],
                       fill=SUN + (255,), width=max(2, int(n * 0.03)))
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=SUN + (255,))

    def cloud(cx, cy, w, col=cloud_col):
        h = w * 0.55
        d.ellipse([cx - w * 0.5, cy - h * 0.1, cx - w * 0.1, cy + h * 0.5], fill=col)
        d.ellipse([cx - w * 0.3, cy - h * 0.55, cx + w * 0.2, cy + h * 0.5], fill=col)
        d.ellipse([cx, cy - h * 0.3, cx + w * 0.5, cy + h * 0.5], fill=col)
        d.rectangle([cx - w * 0.3, cy + h * 0.1, cx + w * 0.3, cy + h * 0.5], fill=col)

    if kind == "sun":
        sun(n / 2, n / 2, n * 0.22)
    elif kind == "partly":
        sun(n * 0.38, n * 0.36, n * 0.17)
        cloud(n * 0.58, n * 0.58, n * 0.62)
    elif kind == "cloud":
        cloud(n * 0.5, n * 0.45, n * 0.7)
    elif kind == "fog":
        cloud(n * 0.5, n * 0.35, n * 0.62)
        for i, yy in enumerate((0.68, 0.8, 0.92)):
            d.line([(n * 0.2, n * yy), (n * 0.8, n * yy)], fill=(150, 168, 156, 255), width=int(n * 0.04))
    elif kind in ("rain", "storm", "snow"):
        cloud(n * 0.5, n * 0.34, n * 0.66, (160, 170, 160, 255) if kind == "storm" else cloud_col)
        if kind == "rain":
            for xx in (0.34, 0.5, 0.66):
                d.line([(n * (xx + 0.035), n * 0.68), (n * (xx - 0.035), n * 0.9)], fill=BLUE + (255,), width=int(n * 0.045))
        elif kind == "snow":
            for xx, yy in ((0.34, 0.74), (0.5, 0.88), (0.66, 0.74)):
                r = n * 0.035
                d.ellipse([n * xx - r, n * yy - r, n * xx + r, n * yy + r], fill=(240, 244, 236, 255))
        else:
            d.polygon([(n * 0.52, n * 0.58), (n * 0.38, n * 0.8), (n * 0.48, n * 0.8),
                       (n * 0.42, n * 0.98), (n * 0.62, n * 0.7), (n * 0.51, n * 0.7)],
                      fill=SUN + (255,))
    return im.resize((px, px), Image.LANCZOS)


def fmt_time(t):
    s = t.strftime("%I:%M%p").lstrip("0").lower()
    return s.replace(":00", "")


def greeting(now):
    return "Good morning" if now.hour < 12 else ("Good afternoon" if now.hour < 18 else "Good evening")


def render(cfg, weather, events, now, w=3840, h=2160):
    c = Canvas(w, h)
    today = now.date()
    L, R = 80, 1840  # left / right margins (design units)
    LOFF = 58 + (284 - 302) // 2  # centres the greeting/date block on the weather card (ink spans y 58-232 unshifted)
    CX, CY, CW, CH = 620, 52, 1220, 284

    # ---- top left: greeting, weekday, date -------------------------------------
    gtxt = greeting(now) + (f", {cfg['name']}" if cfg.get("name") else "")
    gmax = CX - 70 - L  # keep a generous gap before the weather card
    gsize = 36
    while gsize > 24 and c.width(gtxt, gsize) > gmax:
        gsize -= 1
    c.text(L, 52 + LOFF + (36 - gsize) // 2, c.fit(gtxt, gsize, gmax), gsize, DIM)
    wk = now.strftime("%A")
    size = 104
    while size > 60 and c.width(wk, size, "bold") > 440:
        size -= 4
    c.text(L, 98 + LOFF, wk, size, TXT, "bold")
    c.text(L, 98 + LOFF + int(size * 1.12), f"{now.day} {now.strftime('%B %Y')}", 44, AMBER, "medium")

    # ---- top middle: today's weather, 7am - 7pm ------------------------------------
    c.card(CX, CY, CW, CH)
    if weather is None:
        c.text(CX + 36, CY + 120, "Weather unavailable", 36, DIM, "medium")
        weather = {"now": None, "days": [], "hours": []}
    else:
        wd = weather["days"][0]
        hrs = weather.get("hours") or []
        n = max(1, len(hrs))
        colw = (CW - 40) / n
        for k, hrow in enumerate(hrs):
            cx = CX + 20 + colw * (k + 0.5)
            hl = f"{hrow['hour'] % 12 or 12}{'am' if hrow['hour'] < 12 else 'pm'}"
            c.text(cx, CY + 16, hl, 28, AMBER, "bold", anchor="ma")
            c.paste_icon(wmo_kind(hrow["code"]), cx, CY + 100, 84)
            c.temp_centered(cx, CY + 146, round(hrow['temp']), 44, TXT, "medium")
            c.text_ink(cx, CY + 204, fmt_mm(hrow['rain']).replace(" mm", ""), 32, BLUE)
            c.text(cx, CY + 240, "mm", 21, BLUE, anchor="ma")

    # ---- bottom: next 7 days (most of the screen) ----------------------------------
    HY = 366
    c.text(L, HY, "THE WEEK AHEAD", 30, AMBER, "bold")
    c.d.line([(c.S(L), c.S(HY + 44)), (c.S(R), c.S(HY + 44))], fill=FAINT, width=max(1, c.S(2)))
    gap, n = 14, 7
    cw = (R - L - gap * (n - 1)) / n
    top, ch = HY + 62, 1030 - (HY + 62)
    for i in range(0, 7):
        day = today + dt.timedelta(days=i)
        x = L + i * (cw + gap)
        evs = events.get(day, [])
        base = CARD
        c.card(x, top, cw, ch, fill=base, r=18, outline=TODAY_BORDER if i == 0 else None, outline_w=3)
        c.text(x + 16, top + 12, "TODAY" if i == 0 else day.strftime("%a").upper(), 34, AMBER, "bold")
        c.text(x + cw - 16, top + 18, f"{day.day} {day.strftime('%b')}", 26, DIM, anchor="ra")
        wdx = next((d for d in weather["days"] if d["date"] == day), None)
        if wdx:
            c.paste_icon(wmo_kind(wdx["code"]), x + 44, top + 118, 68)
            hi = f"{round(wdx['hi'])}\u00b0"
            c.text(x + 90, top + 66, hi, 46, TXT, "medium")
            c.text(x + 90 + c.width(hi, 46, "medium") + 8, top + 80, f"{round(wdx['lo'])}\u00b0", 28, DIM)
            c.text(x + 90, top + 128, fmt_mm(wdx['rain']), 28, BLUE)
        # divider, then the day's events (wrapped, never clipped mid-word)
        c.d.line([(c.S(x + 16), c.S(top + 176)), (c.S(x + cw - 16), c.S(top + 176))],
                 fill=FAINT, width=max(1, c.S(1)))
        yy, lh, tlh = top + 196, 38, 30  # event line height, time-label line height
        bottom = top + ch - 14
        shown = 0
        # all-day events first (boxed, like Google Calendar), then timed events by time
        evs = sorted(evs, key=lambda e: (not e["all_day"], e["ci"] if e["all_day"] else 0, e["time"] if e["time"] else 0)
                     ) if all(e["all_day"] or e["time"] for e in evs) else evs
        for ev in evs:
            col = ev["color"]
            if ev["all_day"]:
                blh, bpad = 34, 9
                lines = c.wrap(ev["title"], 28, cw - 32 - 24, "medium", max_lines=3)
                need = bpad * 2 + len(lines) * blh
                more_room = 34 if len(evs) - shown > 1 else 0
                if yy + need + more_room > bottom and shown > 0:
                    break
                fill = mix(base, col, 0.30)
                c.card(x + 12, yy, cw - 24, need, fill=fill, r=10)
                for k, ln in enumerate(lines):
                    c.text(x + 24, yy + bpad + k * blh, ln, 28, col, "medium")
                yy += need + 10
                shown += 1
                continue
            wt = "regular"
            tlabel = fmt_time(ev["time"]).upper().replace("AM", " AM").replace("PM", " PM")
            lines = c.wrap(ev["title"], 30, cw - 32, wt, max_lines=3)
            need = tlh + len(lines) * lh
            more_room = 34 if len(evs) - shown > 1 else 0  # keep room for the "+N more" line
            if yy + need + more_room > bottom and shown > 0:
                break
            c.text(x + 16, yy + 2, tlabel, 23, col, "bold")
            yy += tlh
            for ln in lines:
                c.text(x + 16, yy, ln, 30, TXT, wt)
                yy += lh
            yy += 14
            shown += 1
        if shown < len(evs):
            c.text(x + 16, min(yy, bottom - 28), f"+{len(evs) - shown} more", 26, DIM)

    c.text(R, 1048, f"Updated {now.strftime('%a')} {now.day} {now.strftime('%b')}, {fmt_time(now)}", 20, FAINT, anchor="ra")
    return c.img


# --------------------------------------------------------------------------
# TV: wake + Art Mode upload
# --------------------------------------------------------------------------
def wake(mac, ip):
    pkt = bytes.fromhex("ff" * 6 + mac.replace(":", "").replace("-", "") * 16)
    targets = ["255.255.255.255", ip.rsplit(".", 1)[0] + ".255"]
    for t in targets:
        for port in (9, 7):
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            try:
                s.sendto(pkt, (t, port))
            except OSError as e:
                log(f"wake to {t}:{port} failed: {e}")
            finally:
                s.close()
    log("wake packets sent")


def wait_for_tv(ip, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        try:
            with socket.create_connection((ip, 8002), timeout=3):
                return True
        except OSError:
            time.sleep(3)
    return False


def tv_connect(cfg):
    from samsungtvws import SamsungTVWS
    return SamsungTVWS(host=cfg["tv_ip"], port=8002,
                       token_file=os.path.join(DATA, "tv_token.txt"),
                       timeout=60, name="FrameMorning")


def call_timeout(fn, secs, label):
    """Run fn() in a helper thread and give up after `secs`. The TV's art service can stay
    silent for ever (a blocked call never returns), so nothing may wait on it without a limit.
    Returns (ok, value); ok is False on timeout or error (logged)."""
    box = {}

    def run():
        try:
            box["v"] = fn()
        except Exception as e:  # noqa: BLE001
            box["e"] = e

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(secs)
    if t.is_alive():
        log(f"{label} timed out after {secs}s")
        return False, None
    if "e" in box:
        log(f"{label} failed: {box['e']!r}")
        return False, None
    return True, box.get("v")


def show_on_tv(cfg, jpg_path, on_stuck=None):
    state_path = os.path.join(DATA, "state.json")
    state = {}
    if os.path.exists(state_path):
        try:
            state = json.load(open(state_path))
        except ValueError:
            pass

    def attempt():
        tv = tv_connect(cfg)
        art = tv.art()
        if not art.supported():
            raise RuntimeError("this TV does not report Art Mode support")
        data = open(jpg_path, "rb").read()
        res = art.upload(data, file_type="JPEG", matte="none")
        content_id = res.get("content_id") if isinstance(res, dict) else res
        if not content_id:
            raise RuntimeError(f"upload returned no content id: {res!r}")
        art.select_image(content_id, show=True)
        return art, content_id

    for n in range(1, 5):
        ok, val = call_timeout(attempt, 75, f"attempt {n} (upload)")
        if ok:
            art, content_id = val
            log(f"uploaded and selected {content_id}")
            old = state.get("content_id")
            if old and old != content_id:
                ok2, _ = call_timeout(lambda: art.delete(old), 20, f"delete previous {old}")
                if ok2:
                    log(f"deleted previous {old}")
            state["content_id"] = content_id
            json.dump(state, open(state_path, "w"))
            return True
        if on_stuck:
            try:
                on_stuck(n)
            except Exception as e:  # noqa: BLE001
                log(f"recovery step failed: {e!r}")
        time.sleep(4)
    log("giving up: the TV did not take the picture")
    return False


# --------------------------------------------------------------------------
def demo_data(today):
    tz = ZoneInfo("UTC")

    def d(n):
        return today + dt.timedelta(days=n)

    def t(n, hh, mm=0):
        return dt.datetime.combine(d(n), dt.time(hh, mm), tz)

    codes = [63, 53, 95, 2, 95, 3, 0, 95]
    his = [22.7, 24.1, 24.4, 27.5, 30.0, 28.2, 29.8, 29.7]
    los = [18.8, 20.8, 21.6, 22.6, 20.9, 20.9, 23.2, 23.4]
    rains = [14.2, 6.0, 9.5, 0.4, 18.3, 0, 0.2, 3.1]
    weather = {"now": {"temp": 22.3, "feels": 24.0, "code": 63},
               "days": [{"date": d(i), "code": codes[i], "hi": his[i], "lo": los[i], "rain": rains[i],
                         "sunrise": "04:56", "sunset": "18:30"} for i in range(8)]}
    hc = [61, 63, 63, 80, 3, 2, 1]
    ht = [20, 21, 22, 23, 23, 22, 21]
    hr = [1.2, 3.4, 4.8, 0.6, 0, 0, 0]
    weather["hours"] = [{"hour": 7 + 2 * i, "code": hc[i], "temp": ht[i], "rain": hr[i]} for i in range(7)]
    ci_of = {"Alex & Sam": 0, "Holidays": 1, "Birthdays": 2}
    ev = lambda title, n, tm=None, cal="Alex & Sam": {
        "title": title, "cal": cal, "ci": ci_of[cal], "color": _rgb(DEFAULT_CAL_COLORS[ci_of[cal]]),
        "all_day": tm is None, "time": tm}
    events = {d(i): [] for i in range(8)}
    events[d(0)] = [ev("Dentist", 0, t(0, 9, 30)), ev("Pick up parcels", 0, t(0, 12)),
                    ev("Yellow & Red Bins", 0, t(0, 16))]
    events[d(1)] = [ev("Dune: Part Three", 1, t(1, 13)), ev("Alex out for dinner?", 1, t(1, 18))]
    events[d(2)] = [ev("AM Baking", 2), ev("PM Icing", 2), ev("Physio", 2, t(2, 12))]
    events[d(3)] = [ev("PM Christmas Lights", 3)]
    events[d(4)] = [ev("Christmas Eve (Regional Holiday)", 4, cal="Holidays"), ev("PM Crafternoon", 4)]
    events[d(5)] = [ev("Christmas Day", 5, cal="Holidays")]
    events[d(6)] = [ev("Alex's Birthday", 6, cal="Birthdays"),
                    ev("Boxing Day (Regional Holiday)", 6, cal="Holidays")]
    events[d(7)] = [ev("Green & Red Bins", 7, t(7, 17))]
    return weather, events


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--render", metavar="OUT.jpg", help="only draw the picture to this file")
    ap.add_argument("--demo", action="store_true", help="use sample data (no network)")
    ap.add_argument("--pair", action="store_true", help="wake TV and pair (accept prompt on TV)")
    ap.add_argument("--no-wake", action="store_true")
    ap.add_argument("--size", default="3840x2160")
    a = ap.parse_args()

    cfg_path = os.path.join(HERE, "config.json")
    cfg = json.load(open(cfg_path)) if os.path.exists(cfg_path) else {}
    cfg.setdefault("timezone", "UTC")
    tz = ZoneInfo(cfg["timezone"])
    now = dt.datetime.now(tz)
    w, h = (int(v) for v in a.size.split("x"))

    if a.pair:
        if not cfg.get("tv_ip"):
            sys.exit("config.json needs tv_ip and tv_mac")
        wake(cfg["tv_mac"], cfg["tv_ip"])
        if not wait_for_tv(cfg["tv_ip"]):
            sys.exit("TV did not come up")
        log("TV is up - ACCEPT THE PROMPT ON THE TV NOW")
        tv = tv_connect(cfg)
        log(f"art mode supported: {tv.art().supported()}")
        log("paired OK; token saved")
        return

    if a.demo:
        weather, events = demo_data(now.date())
        cfg.setdefault("place", "")
    else:
        try:
            weather = fetch_weather(cfg)
        except Exception as e:
            log(f"weather failed: {e!r}")
            weather = None
        events = fetch_events(cfg, now.date())

    img = render(cfg, weather, events, now, w, h)
    out = a.render or os.path.join(HERE, "today.jpg")
    img.save(out, "JPEG", quality=92, subsampling=0)
    log(f"rendered {out} ({w}x{h}, {os.path.getsize(out) // 1024} KB)")
    if a.render:
        return

    if not a.no_wake:
        wake(cfg["tv_mac"], cfg["tv_ip"])
    if not wait_for_tv(cfg["tv_ip"]):
        log("TV never came up on port 8002")
        sys.exit(2)
    time.sleep(10)  # let the Frame finish booting before talking to it
    sys.exit(0 if show_on_tv(cfg, out) else 3)


if __name__ == "__main__":
    main()
