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
import threading
import traceback
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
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
            {"name": c.get("name", ""), "url": c.get("url", "")}
            for c in (o.get("calendars") or [])],
        "morning_enabled": bool(o.get("morning_enabled", True)),
        "morning_time": o.get("morning_time", "06:25"),
        "refresh_enabled": bool(o.get("refresh_enabled", True)),
        "refresh_from": o.get("refresh_from", "07:00"),
        "refresh_to": o.get("refresh_to", "21:00"),
        "refresh_every": int(o.get("refresh_every_minutes", 60)),
        "sleep_time": (o.get("sleep_time") or "").strip(),
        "update_on_start": bool(o.get("update_on_start", True)),
        "art_check_delay": int(o.get("art_check_delay_seconds", 25)),
        "mute_while_waking": bool(o.get("mute_while_waking", True)),
        "restore_sound": bool(o.get("restore_sound_after_waking", True)),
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


# ---------------------------------------------------------------- muting (UPnP)
DMR_PORT = 9197
RC_NS = "urn:schemas-upnp-org:service:RenderingControl:1"
_dmr_url = {}


def _dmr_control_url(ip):
    if ip in _dmr_url:
        return _dmr_url[ip]
    url = "http://%s:%d/upnp/control/RenderingControl1" % (ip, DMR_PORT)
    try:
        import xml.etree.ElementTree as ET
        raw = urllib.request.urlopen("http://%s:%d/dmr" % (ip, DMR_PORT), timeout=3).read()
        root = ET.fromstring(raw)
        for svc in root.iter():
            if svc.tag.endswith("service"):
                kids = {k.tag.split("}")[-1]: (k.text or "") for k in svc}
                if "RenderingControl" in kids.get("serviceType", ""):
                    cu = kids.get("controlURL", "")
                    url = cu if cu.startswith("http") else "http://%s:%d%s" % (ip, DMR_PORT, cu)
    except Exception:  # noqa: BLE001
        pass
    _dmr_url[ip] = url
    return url


def _soap(ip, action, args=""):
    body = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            '<u:%s xmlns:u="%s"><InstanceID>0</InstanceID><Channel>Master</Channel>%s</u:%s>'
            '</s:Body></s:Envelope>') % (action, RC_NS, args, action)
    req = urllib.request.Request(
        _dmr_control_url(ip), data=body.encode(), method="POST",
        headers={"Content-Type": 'text/xml; charset="utf-8"', "SOAPACTION": '"%s#%s"' % (RC_NS, action)})
    return urllib.request.urlopen(req, timeout=3).read().decode()


def get_mute(ip):
    """True / False, or None if the TV's renderer is not answering."""
    try:
        m = re.search(r"<CurrentMute>(\d)</CurrentMute>", _soap(ip, "GetMute"))
        return None if not m else m.group(1) == "1"
    except Exception:  # noqa: BLE001
        return None


def set_mute(ip, on):
    try:
        _soap(ip, "SetMute", "<DesiredMute>%d</DesiredMute>" % (1 if on else 0))
        return True
    except Exception:  # noqa: BLE001
        return False


MUTE = {"prior": None, "thread": None}


def _mute_when_ready(ip, timeout=75):
    end = time.time() + timeout
    while time.time() < end:
        cur = get_mute(ip)
        if cur is not None:
            MUTE["prior"] = cur
            if cur:
                fm.log("TV was already muted; leaving it")
            elif set_mute(ip, True):
                fm.log("muted the TV as it woke")
            else:
                fm.log("could not mute the TV")
            return
        time.sleep(1)
    fm.log("mute: the TV's sound control never answered (not muted)")


def start_wake_mute(cfg):
    MUTE["prior"] = None
    t = threading.Thread(target=_mute_when_ready, args=(cfg["tv_ip"],), daemon=True)
    MUTE["thread"] = t
    t.start()


def restore_mute(cfg):
    t = MUTE.get("thread")
    if t:
        t.join(timeout=5)
    prior = MUTE.get("prior")
    MUTE["thread"] = None
    if prior is False:
        if art_mode(cfg) == "on":
            fm.log("sound restored" if set_mute(cfg["tv_ip"], False) else "could not restore sound")
        else:
            fm.log("TV is not in Art Mode, so it has been left muted")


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
    """Turn the TV on from standby. A TV that has only just gone to standby can ignore the
    first power key, so press again (at most 3 presses in all) if it still reports standby."""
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
    for attempt in range(1, 4):
        press_power(cfg)
        if wait_state(cfg["tv_ip"], "on", 20):
            return True
        # Re-check right before pressing again: a second press on a TV that has just woken
        # would switch it back off.
        if power_state(cfg["tv_ip"]) == "on":
            return True
        fm.log("TV still in standby after press %d" % attempt)
        if attempt < 3:
            time.sleep(5)
    fm.log("TV still not on (state %s)" % power_state(cfg["tv_ip"]))
    return False


def art_mode(cfg, secs=20, quiet=False):
    ok, val = fm.call_timeout(lambda: fm.tv_connect(cfg).art().get_artmode(), secs, "art mode check",
                              quiet=quiet)
    return val if ok else None


def send_key(cfg, key):
    """Send one remote key through Home Assistant's remote entity (or directly)."""
    if cfg["remote_entity"]:
        try:
            ha_api("POST", "/services/remote/send_command",
                   {"entity_id": cfg["remote_entity"], "command": key})
            return True
        except Exception as e:  # noqa: BLE001
            fm.log("%s via Home Assistant failed: %r" % (key, e))
    ok, _ = fm.call_timeout(lambda: fm.tv_connect(cfg).send_key(key), 20, key)
    return ok


def unstick_tv(cfg, attempt):
    """The TV's art service is not answering (typically because it woke into an app such as
    Samsung TV Plus). Leave the app, then the caller tries the upload again."""
    keys = ["KEY_HOME", "KEY_EXIT", "KEY_HOME"]
    key = keys[min(attempt - 1, len(keys) - 1)]
    fm.log("TV art service not answering (attempt %d); sending %s to leave the current app" % (attempt, key))
    send_key(cfg, key)
    time.sleep(8)
    mode = art_mode(cfg)
    fm.log("art service after %s: %s" % (key, "answering, art mode " + str(mode) if mode is not None else "still silent"))


# ---------------------------------------------------------------- the work
THEME_PATH = os.path.join(os.environ["FM_DATA"], "theme.json")
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def load_theme():
    t = {}
    try:
        saved = json.load(open(THEME_PATH))
        t = {k: v for k, v in saved.items() if k in fm.THEME_DEFAULTS and HEX_RE.match(str(v))}
    except (OSError, ValueError):
        pass
    return {**fm.THEME_DEFAULTS, **t}


def save_theme(new):
    clean = {k: v.lower() for k, v in new.items() if k in fm.THEME_DEFAULTS and HEX_RE.match(str(v))}
    json.dump({**load_theme(), **clean}, open(THEME_PATH, "w"))


def build_picture(cfg):
    fm.apply_theme(load_theme())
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


def close_stray_apps(cfg):
    """Best effort (time limited): close apps the TV may restore after waking."""
    fm.call_timeout(lambda: _close_stray_apps(cfg), 30, "close apps")


def _close_stray_apps(cfg):
    try:
        tv = fm.tv_connect(cfg)
        for app_id in ("org.tizen.browser",):
            try:
                st = tv.rest_app_status(app_id)
                if isinstance(st, dict) and st.get("running"):
                    tv.rest_app_close(app_id)
                    fm.log("closed app %s" % app_id)
            except Exception as e:  # noqa: BLE001
                fm.log("app check %s: %r" % (app_id, e))
    except Exception as e:  # noqa: BLE001
        fm.log("close apps failed: %r" % (e,))


def settle_art_mode(cfg, wait=25):
    """After waking, watch (read-only) for the TV to report Art Mode, every couple of seconds for
    up to `wait` seconds, and stop as soon as it does. Only if it never does, correct it ONCE."""
    t0 = time.time()
    end = t0 + wait
    time.sleep(min(4, wait))
    mode = None
    while True:
        mode = art_mode(cfg, secs=6, quiet=True)
        if mode == "on" or time.time() >= end:
            break
        time.sleep(2)
    if mode != "on":
        mode = art_mode(cfg)
    fm.log("art mode check: %s (after %ds)" % (mode, time.time() - t0))
    if mode == "on":
        return
    close_stray_apps(cfg)
    state_path = os.path.join(os.environ["FM_DATA"], "state.json")
    try:
        def fix():
            art = fm.tv_connect(cfg).art()
            art.set_artmode("on")
            cid = json.load(open(state_path)).get("content_id")
            if cid:
                art.select_image(cid, show=True)
        if not fm.call_timeout(fix, 40, "put the picture back")[0]:
            return
        fm.log("put the picture back in Art Mode (one-time correction)")
    except Exception as e:  # noqa: BLE001
        fm.log("could not restore Art Mode: %r" % (e,))


def early_art_mode(cfg, budget=20):
    """As soon as the TV is on, ask for Art Mode so it shows the previous picture instead of
    whatever app it resumed. A TV that is still booting may ignore it, so retry for a while."""
    end = time.time() + budget
    n = 0
    while time.time() < end:
        n += 1
        result = {}

        def go():
            try:
                fm.tv_connect(cfg).art().set_artmode("on")
                result["ok"] = True
            except Exception as e:  # noqa: BLE001
                result["err"] = e

        t = threading.Thread(target=go, daemon=True)
        t.start()
        t.join(8)
        if result.get("ok"):
            fm.log("asked for Art Mode early (try %d)" % n)
            return True
        time.sleep(1)
    fm.log("early Art Mode request not accepted; carrying on")
    return False


def morning_update(cfg):
    fm.log("== morning update ==")
    out = build_picture(cfg)
    state0 = power_state(cfg["tv_ip"])
    woke = state0 != "on"
    pre_uploaded = False
    if state0 == "standby":
        # The art service answers while the TV is off, so the new picture goes up first and the
        # TV wakes already showing it. If this fails, the usual wake-then-upload route follows.
        pre_uploaded = fm.show_on_tv(cfg, out, show=False, attempts=1, per_try=30)
        fm.log("picture uploaded before waking the TV" if pre_uploaded
               else "could not upload while the TV is in standby; will upload after waking")
    if woke and cfg["mute_while_waking"]:
        start_wake_mute(cfg)
    if not ensure_on(cfg):
        fm.log("could not turn the TV on; giving up for today")
        return
    if not pre_uploaded:
        early_art_mode(cfg)
    close_stray_apps(cfg)
    if pre_uploaded:
        pass
    elif not fm.show_on_tv(cfg, out, on_stuck=lambda n: unstick_tv(cfg, n)):
        if woke and cfg["mute_while_waking"]:
            fm.log("TV left muted: the picture is not on it and it may not be in Art Mode")
        fm.log("morning update failed: the picture is not on the TV")
        return
    if art_mode(cfg) != "on":
        ok, _ = fm.call_timeout(lambda: fm.tv_connect(cfg).art().set_artmode("on"), 20, "switch to Art Mode")
        if ok:
            fm.log("switched to Art Mode")
    if cfg["art_check_delay"] > 0:
        settle_art_mode(cfg, cfg["art_check_delay"])
    else:
        fm.log("art mode check is turned off")
    if woke and cfg["mute_while_waking"]:
        final = art_mode(cfg)
        if final != "on":
            fm.log("TV is not in Art Mode (%s): left muted so no app can make a sound" % final)
        elif cfg["restore_sound"]:
            restore_mute(cfg)
        else:
            fm.log("TV left muted (the mute icon stays on screen while muted; turn on 'Restore sound after waking' to remove it)")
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


JOB_LOCK = threading.Lock()
STATE = {"running": ""}


def standby_test(cfg):
    """Diagnostic: while the TV is in standby, try to upload the picture without switching it on."""
    ip = cfg["tv_ip"]
    fm.log("== standby upload test ==")
    st = power_state(ip)
    if st != "standby":
        fm.log("standby test not run: the TV is %s. Switch the TV off, wait a minute, then run it again." % st)
        return
    out = build_picture(cfg)
    t0 = time.time()

    def attempt():
        tv = fm.tv_connect(cfg)
        art = tv.art()
        if not art.supported():
            raise RuntimeError("art service did not report support")
        res = art.upload(open(out, "rb").read(), file_type="JPEG", matte="none")
        cid = res.get("content_id") if isinstance(res, dict) else res
        if not cid:
            raise RuntimeError("upload returned no content id: %r" % (res,))
        art.select_image(cid, show=False)
        return art, cid

    ok, val = fm.call_timeout(attempt, 45, "standby upload")
    secs = int(time.time() - t0)
    if ok:
        art, cid = val
        fm.log("STANDBY TEST RESULT: upload accepted in %ds while the TV was in standby (%s)." % (secs, cid))
        state_path = os.path.join(os.environ["FM_DATA"], "state.json")
        try:
            state = json.load(open(state_path)) if os.path.exists(state_path) else {}
            old = state.get("content_id")
            if old and old != cid:
                fm.call_timeout(lambda: art.delete(old), 20, "delete previous %s" % old)
            state["content_id"] = cid
            json.dump(state, open(state_path, "w"))
        except (OSError, ValueError):
            pass
    else:
        fm.log("STANDBY TEST RESULT: no upload after %ds. The art service does not work in standby." % secs)
    after = power_state(ip)
    fm.log("standby test: the TV is now %s." % after)
    if after == "on":
        fm.log("the test woke the TV; muting it until Art Mode is confirmed.")
        start_wake_mute(cfg)


def preview_only(cfg):
    fm.log("== preview (TV not touched) ==")
    build_picture(cfg)


def run_job(cfg, job, blocking=True):
    """Run one job. Only one runs at a time. Returns False if busy (non-blocking)."""
    if not JOB_LOCK.acquire(blocking=blocking):
        return False
    STATE["running"] = job
    try:
        if job == "morning":
            morning_update(cfg)
        elif job == "refresh":
            quiet_refresh(cfg)
        elif job == "sleep":
            sleep_tv(cfg)
        elif job == "preview":
            preview_only(cfg)
        elif job == "standbytest":
            standby_test(cfg)
    except Exception:  # noqa: BLE001
        fm.log("job %s crashed: %s" % (job, traceback.format_exc().replace("\n", " | ")))
    finally:
        STATE["running"] = ""
        JOB_LOCK.release()
    return True


# ---------------------------------------------------------------- web panel
PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Frame Morning</title>
<style>
body{font-family:system-ui,sans-serif;margin:0;padding:16px;background:var(--card-background-color,#fff);color:var(--primary-text-color,#222)}
h2{margin:0 0 12px}#cols{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:8px 16px;margin-bottom:12px}
#cols label{display:flex;align-items:center;gap:10px;font-size:14px}#cols input{width:48px;height:32px;padding:0;border:1px solid #8886;border-radius:6px;background:none}
.row{display:flex;flex-wrap:wrap;gap:12px;margin-bottom:12px}
button{flex:1 1 220px;padding:12px 14px;border:0;border-radius:10px;background:#03a9f4;color:#fff;font-size:15px;cursor:pointer;text-align:left}
button small{display:block;opacity:.85;margin-top:3px;font-size:12px}button:disabled{opacity:.45;cursor:default}
#st{margin:8px 0;font-weight:600}img{max-width:100%;border-radius:8px;border:1px solid #8884}
pre{background:#1e1e1e;color:#ddd;padding:10px;border-radius:8px;max-height:260px;overflow:auto;font-size:12px;white-space:pre-wrap}
</style>
<h2>Frame Morning Summary</h2>
<div class=row>
<button data-job=preview>Preview only<small>Draw the picture below. Does not touch the TV.</small></button>
<button data-job=refresh>Refresh now<small>Update the picture if the TV is already on in Art Mode.</small></button>
<button data-job=morning>Wake TV and show now<small>Full morning routine: turns the TV on if needed.</small></button>
<button data-job=standbytest>Test: upload while TV is in standby<small>Switch the TV off first. Tries to upload without turning it on.</small></button>
</div>
<div id=st>Loading...</div>
<img id=pv alt="Latest picture">
<h3>Colours</h3>
<div id=cols></div>
<div class=row><button id=savecol>Save colours and preview<small>Draws the picture below with these colours. Press Refresh now to send it to the TV.</small></button>
<button id=resetcol>Reset to defaults<small>Back to the bedroom colours.</small></button></div>
<small>The Frame shows dark colours darker than a screen does, so judge the final result on the TV.</small>
<h3>Log</h3><pre id=log></pre>
<script>
const st=document.getElementById('st'),lg=document.getElementById('log'),pv=document.getElementById('pv');
let lastRun='x';
async function poll(){try{const r=await (await fetch('api/status')).json();
st.textContent=r.running?('Running: '+r.running+' ...'):'Idle';
document.querySelectorAll('button').forEach(b=>b.disabled=!!r.running);
lg.textContent=r.log;lg.scrollTop=lg.scrollHeight;
if(r.picture_time!==lastRun){lastRun=r.picture_time;pv.src='preview.jpg?'+r.picture_time}}catch(e){st.textContent='Cannot reach add-on'}}
document.querySelectorAll('button').forEach(b=>b.onclick=async()=>{
const r=await fetch('api/run?job='+b.dataset.job,{method:'POST'});
st.textContent=r.ok?'Started...':'Busy, try again in a moment';poll()});
const LABELS={background:'Background',panel:'Panels',text:'Main text',text_secondary:'Secondary text',text_faint:'Faint text',accent:'Headings and times',today_border:'Today outline',sun:'Sun and lightning',cloud:'Clouds',rain:'Rain'};
async function loadCols(){const r=await (await fetch('api/theme')).json();const d=document.getElementById('cols');d.innerHTML='';
CALS=r.calendars.map((n,i)=>['cal_'+(i+1),n]);
for(const [k,t] of [...Object.entries(LABELS),...CALS]){const l=document.createElement('label');l.innerHTML='<input type=color id=c_'+k+' value='+r.colors[k]+'>';l.appendChild(document.createTextNode(t));d.appendChild(l)}}
let CALS=[];
function readCols(){const o={};for(const k of [...Object.keys(LABELS),...CALS.map(c=>c[0])])o[k]=document.getElementById('c_'+k).value;return o}
document.getElementById('savecol').onclick=async()=>{await fetch('api/theme',{method:'POST',body:JSON.stringify(readCols())});
await fetch('api/run?job=preview',{method:'POST'});st.textContent='Drawing preview...';poll()};
document.getElementById('resetcol').onclick=async()=>{await fetch('api/theme',{method:'POST',body:JSON.stringify({reset:true})});
await loadCols();await fetch('api/run?job=preview',{method:'POST'});poll()};
loadCols();poll();setInterval(poll,2000);
</script>"""


def make_handler(cfg):
    data_dir = os.environ["FM_DATA"]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # keep the add-on log clean
            pass

        def _ok_client(self):
            return self.client_address[0] in ("172.30.32.2", "127.0.0.1", "::1")

        def _send(self, code, body, ctype):
            if isinstance(body, str):
                body = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self._ok_client():
                return self._send(403, "forbidden", "text/plain")
            path = urlparse(self.path).path
            if path.endswith("/api/status"):
                try:
                    lines = open(fm.LOG_PATH).read().splitlines()[-40:]
                except OSError:
                    lines = []
                img = os.path.join(data_dir, "today.jpg")
                ptime = str(int(os.path.getmtime(img))) if os.path.exists(img) else ""
                return self._send(200, json.dumps({"running": STATE["running"], "log": "\n".join(lines),
                                                   "picture_time": ptime}), "application/json")
            if path.endswith("/api/theme"):
                return self._send(200, json.dumps({"colors": load_theme(), "defaults": fm.THEME_DEFAULTS,
                                              "calendars": [c.get("name") or f"Calendar {i + 1}" for i, c in
                                                            enumerate(load_cfg()["calendars"][:fm.MAX_CALENDARS])]}),
                                  "application/json")
            if path.endswith("/preview.jpg"):
                img = os.path.join(data_dir, "today.jpg")
                if os.path.exists(img):
                    return self._send(200, open(img, "rb").read(), "image/jpeg")
                return self._send(404, "no picture yet", "text/plain")
            return self._send(200, PAGE, "text/html; charset=utf-8")

        def do_POST(self):
            if not self._ok_client():
                return self._send(403, "forbidden", "text/plain")
            u = urlparse(self.path)
            if u.path.endswith("/api/theme"):
                try:
                    n = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(n).decode() or "{}")
                    if body.get("reset"):
                        if os.path.exists(THEME_PATH):
                            os.remove(THEME_PATH)
                    else:
                        save_theme(body)
                    return self._send(200, "saved", "text/plain")
                except Exception as e:  # noqa: BLE001
                    return self._send(400, repr(e), "text/plain")
            job = (parse_qs(u.query).get("job") or [""])[0]
            if not u.path.endswith("/api/run") or job not in ("preview", "refresh", "morning", "standbytest"):
                return self._send(400, "bad request", "text/plain")
            if JOB_LOCK.locked():
                return self._send(409, "busy", "text/plain")
            threading.Thread(target=run_job, args=(cfg, job, False), daemon=True).start()
            return self._send(202, "started", "text/plain")

    return Handler


def start_panel(cfg):
    try:
        srv = ThreadingHTTPServer(("0.0.0.0", 8099), make_handler(cfg))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        fm.log("control panel listening on port 8099 (open it from the sidebar)")
    except OSError as e:
        fm.log("could not start control panel: %r" % (e,))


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
    start_panel(cfg)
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
