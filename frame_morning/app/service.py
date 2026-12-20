#!/usr/bin/env python3
"""Frame Morning Summary - Home Assistant add-on service.

Runs forever. At the configured morning time it wakes the Frame (if it is in
standby), draws today's summary and shows it in Art Mode. Through the day it
quietly refreshes the picture, but only while the TV is already on and showing
Art Mode, so it never wakes or interrupts the TV.
"""
import datetime as dt
import json
import os
import re
import socket
import ssl
import sys
import time
import traceback
import urllib.request
from zoneinfo import ZoneInfo

os.environ.setdefault("FM_DATA", "/data")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import frame_morning as fm  # noqa: E402

OPTIONS_PATH = os.environ.get("FM_OPTIONS", "/data/options.json")
SUPERVISOR = os.environ.get("FM_SUPERVISOR", "http://supervisor")
TOKEN = os.environ.get("SUPERVISOR_TOKEN", "")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


# ---------------------------------------------------------------- HA API
def ha_api(method, path, body=None, timeout=15):
    if not TOKEN:
        raise RuntimeError("no SUPERVISOR_TOKEN (is homeassistant_api enabled?)")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        SUPERVISOR + "/core/api" + path, data=data, method=method,
        headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def ha_defaults():
    """Home location / time zone configured in Home Assistant."""
    try:
        c = ha_api("GET", "/config")
        return {"latitude": c.get("latitude"), "longitude": c.get("longitude"),
                "timezone": c.get("time_zone"), "location_name": c.get("location_name")}
    except Exception as e:  # noqa: BLE001
        fm.log("could not read Home Assistant config: %r" % (e,))
        return {}


# ---------------------------------------------------------------- options
def load_cfg():
    o = json.load(open(OPTIONS_PATH))
    d = ha_defaults()
    cfg = {
        "name": (o.get("person_name") or "").strip() or "there",
        "place": (o.get("location_name") or "").strip() or d.get("location_name") or "",
        "latitude": o.get("latitude") if o.get("latitude") is not None else d.get("latitude"),
        "longitude": o.get("longitude") if o.get("longitude") is not None else d.get("longitude"),
        "timezone": (o.get("timezone") or "").strip() or d.get("timezone") or "UTC",
        "tv_ip": (o.get("tv_ip") or "").strip(),
        "tv_mac": (o.get("tv_mac") or "").strip(),
        "remote_entity": (o.get("tv_remote_entity") or "").strip(),
        "calendars": [
            {"name": c.get("name", ""), "url": c.get("url", ""), "kind": c.get("kind") or "events"}
            for c in (o.get("calendars") or [])],
        "morning_enabled": bool(o.get("morning_enabled", True)),
        "morning_time": o.get("morning_time", "06:25"),
        "refresh_enabled": bool(o.get("refresh_enabled", True)),
        "refresh_from": o.get("refresh_from", "07:00"),
        "refresh_to": o.get("refresh_to", "21:00"),
        "refresh_every": int(o.get("refresh_every_minutes", 60)),
        "sleep_time": (o.get("sleep_time") or "").strip(),
        "update_on_start": bool(o.get("update_on_start", True)),
    }
    for k in ("morning_time", "refresh_from", "refresh_to"):
        if not TIME_RE.match(cfg[k]):
            raise ValueError("option %s must look like 06:25, got %r" % (k, cfg[k]))
    if cfg["sleep_time"] and not TIME_RE.match(cfg["sleep_time"]):
        raise ValueError("sleep_time must look like 22:30 or be empty")
    if not cfg["tv_ip"]:
        raise ValueError("Set the TV's IP address in the add-on Configuration tab.")
    if cfg["latitude"] is None or cfg["longitude"] is None:
        raise ValueError("No location: set latitude/longitude, or set your home location in Home Assistant.")
    return cfg


# ---------------------------------------------------------------- TV helpers
def power_state(ip):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen("https://%s:8002/api/v2/" % ip, timeout=6, context=ctx) as r:
            return json.loads(r.read().decode()).get("device", {}).get("PowerState", "unknown")
    except Exception:  # noqa: BLE001
        return None


def wait_state(ip, want, timeout):
    end = time.time() + timeout
    while time.time() < end:
        if power_state(ip) == want:
            return True
        time.sleep(3)
    return False


def press_power(cfg):
    """Send KEY_POWER. Prefer Home Assistant's own remote entity (most reliable)."""
    if cfg["remote_entity"]:
        try:
            ha_api("POST", "/services/remote/send_command",
                   {"entity_id": cfg["remote_entity"], "command": "KEY_POWER"})
            fm.log("sent KEY_POWER via %s" % cfg["remote_entity"])
            return True
        except Exception as e:  # noqa: BLE001
            fm.log("KEY_POWER via Home Assistant failed: %r" % (e,))
    try:
        fm.tv_connect(cfg).send_key("KEY_POWER")
        fm.log("sent KEY_POWER directly")
        return True
    except Exception as e:  # noqa: BLE001
        fm.log("direct KEY_POWER failed: %r" % (e,))
        return False


def ensure_on(cfg):
    st = power_state(cfg["tv_ip"])
    fm.log("TV power state: %s" % st)
    if st == "on":
        return True
    if cfg["tv_mac"]:
        try:
            fm.wake(cfg["tv_mac"], cfg["tv_ip"])
        except Exception as e:  # noqa: BLE001
            fm.log("wake-on-LAN failed: %r" % (e,))
        if wait_state(cfg["tv_ip"], "on", 15):
            return True
    press_power(cfg)
    if wait_state(cfg["tv_ip"], "on", 60):
        return True
    st = power_state(cfg["tv_ip"])
    fm.log("TV still not on (state %s)" % st)
    return False


def art_mode(cfg):
    try:
        return fm.tv_connect(cfg).art().get_artmode()
    except Exception as e:  # noqa: BLE001
        fm.log("art mode check failed: %r" % (e,))
        return None


# ---------------------------------------------------------------- the work
def build_picture(cfg):
    tz = ZoneInfo(cfg["timezone"])
    now = dt.datetime.now(tz)
    wcfg = dict(cfg)
    try:
        weather = fm.fetch_weather(wcfg)
    except Exception as e:  # noqa: BLE001
        fm.log("weather failed: %r" % (e,))
        weather = None
    events = fm.fetch_events(cfg, now.date())
    out = os.path.join(os.environ["FM_DATA"], "today.jpg")
    fm.render(cfg, weather, events, now).save(out, "JPEG", quality=92, subsampling=0)
    fm.log("picture rendered")
    return out


def morning_update(cfg):
    fm.log("== morning update ==")
    out = build_picture(cfg)
    if not ensure_on(cfg):
        fm.log("could not turn the TV on; giving up for today")
        return
    time.sleep(8)
    if not fm.show_on_tv(cfg, out):
        return
    if art_mode(cfg) != "on":
        try:
            fm.tv_connect(cfg).art().set_artmode("on")
            fm.log("switched to Art Mode")
        except Exception as e:  # noqa: BLE001
            fm.log("could not switch to Art Mode: %r" % (e,))
    fm.log("morning update done")


def quiet_refresh(cfg, reason="refresh"):
    st = power_state(cfg["tv_ip"])
    if st != "on":
        fm.log("%s skipped: TV is %s" % (reason, st))
        return
    mode = art_mode(cfg)
    if mode != "on":
        fm.log("%s skipped: TV is not in Art Mode (%s)" % (reason, mode))
        return
    out = build_picture(cfg)
    if fm.show_on_tv(cfg, out):
        fm.log("%s done" % reason)


def sleep_tv(cfg):
    st = power_state(cfg["tv_ip"])
    if st != "on":
        return
    fm.log("== bedtime: turning the TV off ==")
    press_power(cfg)


# ---------------------------------------------------------------- scheduling
def minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def due(cfg, now, fired):
    """Which jobs should run at this local time? `fired` remembers slots already run."""
    mins = now.hour * 60 + now.minute
    today = now.date().isoformat()
    jobs = []

    def once(key, slot):
        k = (key, today, slot)
        if k in fired:
            return False
        fired.add(k)
        return True

    if cfg["morning_enabled"] and mins == minutes(cfg["morning_time"]) and once("morning", mins):
        jobs.append("morning")
    if cfg["sleep_time"] and mins == minutes(cfg["sleep_time"]) and once("sleep", mins):
        jobs.append("sleep")
    if cfg["refresh_enabled"]:
        a, b, step = minutes(cfg["refresh_from"]), minutes(cfg["refresh_to"]), cfg["refresh_every"]
        if a <= mins <= b and (mins - a) % step == 0 and mins != minutes(cfg["morning_time"]) \
                and once("refresh", mins):
            jobs.append("refresh")
    if len(fired) > 500:  # forget old days
        for k in [k for k in fired if k[1] != today]:
            fired.discard(k)
    return jobs


def run_job(cfg, job):
    try:
        if job == "morning":
            morning_update(cfg)
        elif job == "refresh":
            quiet_refresh(cfg)
        elif job == "sleep":
            sleep_tv(cfg)
    except Exception:  # noqa: BLE001
        fm.log("job %s crashed: %s" % (job, traceback.format_exc().replace("\n", " | ")))


def main():
    # keep the log file small
    lp = fm.LOG_PATH
    try:
        if os.path.exists(lp) and os.path.getsize(lp) > 200_000:
            os.remove(lp)
    except OSError:
        pass
    fm.log("Frame Morning Summary starting")
    try:
        cfg = load_cfg()
    except Exception as e:  # noqa: BLE001
        fm.log("CONFIG PROBLEM: %s" % (e,))
        fm.log("Fix it in the add-on's Configuration tab, then restart the add-on.")
        while True:
            time.sleep(3600)
    fm.log("TV %s | morning %s%s | refresh %s-%s every %d min | %d calendar(s) | %s"
           % (cfg["tv_ip"], cfg["morning_time"], "" if cfg["morning_enabled"] else " (off)",
              cfg["refresh_from"], cfg["refresh_to"], cfg["refresh_every"], len(cfg["calendars"]),
              cfg["timezone"]))
    if not cfg["calendars"]:
        fm.log("note: no calendars configured yet; only the weather will be shown.")
    if cfg["update_on_start"]:
        time.sleep(5)
        run_job(cfg, "refresh")
    fired = set()
    tz = ZoneInfo(cfg["timezone"])
    while True:
        now = dt.datetime.now(tz)
        for job in due(cfg, now, fired):
            run_job(cfg, job)
        time.sleep(max(1, 30 - (time.time() % 30)))


if __name__ == "__main__":
    main()
