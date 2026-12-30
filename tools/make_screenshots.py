"""Regenerate the README screenshots from made-up data: python tools/make_screenshots.py

Writes docs/images/. The desktop shots are the real windows (never shown on screen); the Android ones are the app's
bundled page in headless Edge or Chrome with a stand-in for the native bridge. Nothing is read from this computer's
history, settings or credentials, and no device or account is contacted.
"""
import datetime as _datetime
import json
import math
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

# a fixed afternoon today, so the shots look the same whenever they are made; set before the app is imported
_real_time = time.time
_shift = _datetime.datetime.now().replace(hour=16, minute=40, second=0, microsecond=0).timestamp() - _real_time()
time.time = lambda: _real_time() + _shift


class _Clock(_datetime.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(time.time(), tz)


_datetime.datetime = _Clock
from datetime import datetime, timedelta  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "images"
TMP = Path(tempfile.mkdtemp(prefix="ef-shots-"))
os.environ["APPDATA"] = str(TMP)              # a throw-away data folder
os.environ["ECOFLOW_DATA_DIR"] = str(TMP / "data")
os.environ["QT_SCALE_FACTOR"] = "1.5"
os.environ.update(EF_EMAIL="someone@example.com", EF_PASSWORD="x", EF_SN="DCEBDEMO0000")
sys.path.insert(0, str(ROOT))

import ecoflow_app.settings as st  # noqa: E402

st.keyring = None                             # never touch the real credential store

from PySide6.QtCore import QRect, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from ecoflow_app.api import Telemetry  # noqa: E402
from ecoflow_app.controller import Controller  # noqa: E402
from ecoflow_app.mainwindow import MainWindow  # noqa: E402
from ecoflow_app.paths import DB_PATH  # noqa: E402
from ecoflow_app.power import (drop_stale_samples, fill_gaps, grid_segments, join_blips, link_battery,  # noqa: E402
                               merge_same_kind, slice_segments)
from ecoflow_app.rules import Dynamic, RulesConfig, ScheduleEntry  # noqa: E402
from ecoflow_app.schedule import day_segments  # noqa: E402

assert str(DB_PATH).startswith(str(TMP)), "refusing to run on real data"

NOW = time.time()
TODAY = datetime.fromtimestamp(NOW).replace(hour=0, minute=0, second=0, microsecond=0)
REGION, GROUP = "odesa", "4.1"
CAPACITY_WH, LIMIT_W, STEP = 3600, 1200, 30
# planned outages per day, in hours, oldest first (the last two entries are today and tomorrow)
PLAN = [[(5, 9), (15, 18)], [(2, 5.5), (12.5, 16)], [(9, 12.5), (19, 22)], [(6, 9.5)], [(0, 3), (13, 16.5)],
        [(8, 11), (18, 21.5)], [(4, 7.5), (12, 15.9)], [(10, 13)]]
LATE = [0.2, -0.1, 0.3, 0.0, 0.15, 0.25, 0.1]          # real outages start and end a bit off the plan


def day_start(offset: int) -> float:
    return (TODAY + timedelta(days=offset)).timestamp()


def hours_string(spans) -> str:
    letters = []
    for h in range(24):
        a = any(x <= h < y for x, y in spans)
        b = any(x <= h + 0.5 < y for x, y in spans)
        letters.append("N" if a and b else "F" if a else "S" if b else "Y")
    return "".join(letters)


def is_outage(ts: float) -> bool:
    d = datetime.fromtimestamp(ts)
    k = (d.date() - TODAY.date()).days + 6
    if not 0 <= k < 7:
        return False
    h = d.hour + d.minute / 60 + d.second / 3600
    return any(a + LATE[k] <= h < b + LATE[k] for a, b in PLAN[k])


def readings():
    """Eight days of half-minute readings of a unit that charges on mains and powers a home without it."""
    soc, t = 70.0, day_start(-7)
    while t < NOW - STEP:
        grid = not is_outage(t)
        hour = (t - day_start(0)) / 3600 % 24
        out = 170 + 110 * math.sin(hour / 24 * math.pi) ** 2 + 25 * math.sin(t / 700)
        charge = min(LIMIT_W, (100 - soc) * 400) if grid else 0
        soc = max(5.0, min(100.0, soc + (charge * 0.9 if grid else -out * 1.1) * STEP / 3600 / CAPACITY_WH * 100))
        yield t, soc, (out + charge) if grid else 0.0, out, grid
        t += STEP


def telemetry(t, soc, inn, out, grid) -> Telemetry:
    return Telemetry(t, soc, inn, out, inn, out, LIMIT_W, 27, int(soc * 9), int((100 - soc) * 2), grid=grid)


# ------------------------------------------------------------------ desktop
def desktop() -> list:
    app = QApplication.instance() or QApplication([])
    ctrl = Controller()
    rows = list(readings())
    for r in rows:
        ctrl.history._last_ts = 0
        ctrl.history.add(telemetry(*r), r[0])
    ctrl.history.schedule_put(REGION, {int(day_start(k - 6)): {GROUP: hours_string(p)} for k, p in enumerate(PLAN)},
                              "demo")
    ctrl.settings = replace(ctrl.settings, outage_region=REGION, outage_group=GROUP)
    ctrl.engine.rules = RulesConfig(automation_enabled=True, default_watts=1200,
                                    schedule=[ScheduleEntry("23:00", "07:00", 600)],
                                    dynamic=Dynamic(True, 95, 1200, 300, soc_low=60, watts_low=1800))
    win = MainWindow(ctrl)
    win.setAttribute(Qt.WA_DontShowOnScreen)
    win.resize(1000, 860)
    win.show()
    soc = round(rows[-1][1])
    live = telemetry(time.time(), soc, 1460, 262, True)
    ctrl._on_telemetry(live)
    ctrl._on_status("Connected")
    ctrl.live.clear()
    for i in range(300):
        out = 262 + 18 * math.sin(i / 17) + 90 * (140 < i < 185)
        ctrl.live.append((time.time() - (300 - i), soc, out + LIMIT_W - 4 + 6 * math.sin(i / 5), out))

    def settle():
        for _ in range(4):
            app.processEvents()
            time.sleep(0.15)

    def save(widget, name):
        settle()
        widget.grab().save(str(OUT / name))

    card = win.dash_card
    card.cmb_range.setCurrentText("5 min")
    win.tabs.setCurrentIndex(0)
    save(win, "windows-dashboard.png")
    win.tabs.setCurrentIndex(1)
    win.stats_outage.cb_overlay.setChecked(True)
    win.stats_outage.cmb.setCurrentText("7 days")
    settle()
    win.stats_outage.refresh()
    win.resize(1000, 1500)                       # tall enough for the outage card to be drawn in full
    save(win.stats_outage, "windows-statistics.png")
    win.tabs.setCurrentIndex(2)
    win.resize(1000, 860)
    save(win, "windows-control.png")
    win.hide()
    return rows


# ------------------------------------------------------------------ Android
KIND = {"nodata": 0, "grid": 1, "outage": 2, "maybe": 3, "emergency": 4}


def android_model() -> dict:
    """The data Model.java hands to the page, built with the desktop's version of the same pipeline."""
    db = sqlite3.connect(str(DB_PATH))
    rows = drop_stale_samples(db.execute("select ts,soc,in_w,out_w,ac_in,ac_out,limit_w,temp,grid,src from samples "
                                         "order by ts").fetchall())
    db.close()
    first, end = day_start(-6), day_start(1)
    real = link_battery(join_blips(merge_same_kind(fill_gaps(grid_segments(rows, first, end, NOW)))))
    days = []
    for k in range(8):
        d0, d1 = day_start(k - 6), day_start(k - 5)
        mine = [(a, b) for a, b in zip(rows, rows[1:]) if d0 <= a[0] < d1 and 0 < b[0] - a[0] <= 300]
        days.append({"start": d0, "end": d1, "hasData": bool(mine),
                     "plan": [[s.start, s.end, KIND[s.kind]] for s in day_segments(int(d0), hours_string(PLAN[k]))],
                     "expected": [[s.start, s.end, KIND[s.kind], s.note]
                                  for s in day_segments(int(d0), hours_string(PLAN[k]))],
                     "inKwh": sum(a[2] * (b[0] - a[0]) for a, b in mine) / 3.6e6,
                     "outKwh": sum(a[3] * (b[0] - a[0]) for a, b in mine) / 3.6e6,
                     "real": [[s.start, s.end, KIND[s.kind], s.soc_start, s.soc_end, s.out_kwh, s.est_seconds,
                               s.manual_seconds] for s in slice_segments(real, d0, d1)]})
    soc = round(rows[-1][1])
    return {"now": NOW, "gaps": [], "group": GROUP, "state": {"name": "charging", "since": NOW - 1500},
            "live": {"ts": NOW - 3, "soc": soc, "in": 1460, "out": 262, "acOut": 250, "limit": LIMIT_W, "temp": 27,
                     "grid": True, "chgMin": 44, "dsgMin": 840},
            "samples": [[r[0], r[1], r[2], r[3]] for r in rows if r[0] >= first - 300], "days": days,
            "setup": {"account": {"connected": True, "email": "someone@example.com", "sn": "DCEBDEMO0000",
                                  "host": "api-e.ecoflow.com", "error": ""},
                      "repo": {"connected": True, "repo": "someone/ecoflow-data", "error": "", "syncedAt": NOW - 240,
                               "samples": len(rows), "scheduleDays": len(PLAN), "group": GROUP},
                      "autoUpdate": True}}


def browser() -> str:
    for path in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                 r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                 "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"):
        if os.path.exists(path):
            return path
    found = shutil.which("chromium") or shutil.which("google-chrome") or shutil.which("msedge")
    if not found:
        raise SystemExit("Edge or Chrome is needed for the Android screenshots")
    return found


def android():
    web = TMP / "web"
    shutil.copytree(ROOT / "android/app/src/main/assets/app", web)
    (web / "mock.js").write_text(
        "const D = Date, NOW_MS = %d; window.Date = class extends D { constructor(...a) { super(...(a.length ? a : [NOW_MS])); } "
        "static now() { return NOW_MS; } }; "
        "window.Native = {ready: () => setTimeout(() => { App.setModel(%s); "
        "App.showTab(location.hash.slice(1) || 'dashboard'); }, 30), refresh(){}, mark(){}, setAutoUpdate(){}};"
        % (NOW * 1000, json.dumps(android_model())), "utf-8")
    page = (web / "index.html").read_text("utf-8")
    page = page.replace('<script src="charts.js"></script>', '<script src="mock.js"></script>\n<script src="charts.js"></script>')
    (web / "index.html").write_text(page, "utf-8")
    exe, width, height, scale = browser(), 390, 844, 2
    shots = []
    for tab in ("dashboard", "statistics"):
        # headless windows have a minimum width, so the phone-sized page sits in a frame and is cropped out
        frame = web / f"frame-{tab}.html"
        frame.write_text(f'<!doctype html><body style="margin:0"><iframe src="index.html#{tab}" '
                         f'style="width:{width}px;height:{height}px;border:0;display:block"></iframe>', "utf-8")
        raw = TMP / f"{tab}.png"
        subprocess.run([exe, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                        f"--user-data-dir={TMP / 'profile'}", f"--force-device-scale-factor={scale}",
                        f"--window-size={max(width, 800)},{height + 100}", "--virtual-time-budget=4000",
                        f"--screenshot={raw}", frame.as_uri()], check=True, capture_output=True, timeout=90)
        shot = QImage(str(raw)).copy(QRect(0, 0, width * scale, height * scale))
        shots.append(shot)
        shot.save(str(OUT / f"android-{tab}.png"))
    gap = 40
    both = QImage(shots[0].width() * 2 + gap, shots[0].height(), QImage.Format_ARGB32)
    both.fill(QColor(0, 0, 0, 0))
    painter = QPainter(both)
    for i, shot in enumerate(shots):
        painter.drawImage(i * (shot.width() + gap), 0, shot)
    painter.end()
    both.save(str(OUT / "android.png"))
    for tab in ("dashboard", "statistics"):
        (OUT / f"android-{tab}.png").unlink()


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    desktop()
    android()
    shutil.rmtree(TMP, ignore_errors=True)
    for f in sorted(OUT.glob("*.png")):
        print(f.name, f.stat().st_size // 1024, "KB")
    sys.stdout.flush()
    os._exit(0)                                # do not wait for the app's background threads
