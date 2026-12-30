"""Reference output for the Android widget's Java port of power.py / schedule.py.

    python tools/make_android_golden.py      # rewrites android/app/src/test/resources/golden.json
"""
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ecoflow_app.power import (apply_marks, drop_stale_samples, fill_gaps, grid_segments, join_blips,  # noqa: E402
                               link_battery, merge_same_kind, resolve_marks, state_since)
from ecoflow_app.schedule import Emergency, add_emergencies, day_segments  # noqa: E402

OUT = ROOT / "android" / "app" / "src" / "test" / "resources" / "golden.json"
KIND = {"nodata": 0, "grid": 1, "outage": 2, "maybe": 3, "emergency": 4}


def random_rows(seed: int) -> list[tuple]:
    """Two installs watching one unit: outages, sleeps, recharges and a replayed old state."""
    rnd = random.Random(seed)
    rows, t, soc, grid = [], 1_000_000, 80.0, 1
    while t < 1_000_000 + 40_000:
        if rnd.random() < 0.03:
            grid = 1 - grid
        step = rnd.choice([30, 30, 40, 60, 90]) if rnd.random() > 0.04 else rnd.randint(200, 9000)
        change = (rnd.uniform(0, 0.6) if grid else -rnd.uniform(0, 0.5)) * step / 40
        if step >= 200:                                   # unrecorded: anything from recharged to well drained
            change = rnd.choice([change, 0.0, -rnd.uniform(0, 6), -rnd.uniform(6, 30)])
        soc = min(100.0, max(1.0, soc + change))
        src = "a" if rnd.random() < 0.7 else "b"
        power = 300 if grid else 0
        rows.append((t, round(soc, 3), power, rnd.randint(20, 400), power, 100, 300, 28, grid, src))
        if rnd.random() < 0.02:         # the mains flicker: one sample of the other state
            rows.append((t + 12, round(soc, 3), 0 if grid else 300, 50, 0 if grid else 300, 50, 300, 28, 1 - grid, src))
        if rnd.random() < 0.02:         # the same source later reports exactly this state again
            later = t + rnd.randint(700, 3000)
            rows.append((later, round(soc, 3), power, 50, power, 50, 300, 28, grid, src))
        t += step
    unique = {r[0]: r for r in rows}
    return [unique[k] for k in sorted(unique)]


def random_marks(seed: int, raw: list) -> list[tuple]:
    """Marks over some stretches without data: whole, partial, overlapping, removed again."""
    rnd = random.Random(seed * 1000)
    marks, at = [], 1.0
    for s in raw:
        if s.kind != "nodata" or rnd.random() < 0.3:
            continue
        for _ in range(rnd.randint(1, 3)):
            a = int(s.start if rnd.random() < 0.5 else rnd.uniform(s.start, s.end))
            b = int(s.end if rnd.random() < 0.5 else rnd.uniform(a, s.end)) + 1
            at += 1
            marks.append((a - 50, b + 50, rnd.choice(["grid", "outage", "outage", "clear"]), at, "pc"))
    rnd.shuffle(marks)
    return marks


def pack(segs, full=True):
    return [[s.start, s.end, KIND[s.kind]]
            + ([s.soc_start, s.soc_end, s.out_kwh, s.manual_seconds] if full else []) for s in segs]


def build() -> dict:
    history = []
    for seed in range(1, 7):
        rows = random_rows(seed)
        t0, t1 = 1_000_000 + 500, 1_000_000 + 86_400
        now = rows[-1][0] + (60 if seed % 2 else 5000)
        raw = grid_segments(drop_stale_samples(rows), t0, t1, now)
        marks = random_marks(seed, raw) if seed > 2 else []
        segs = link_battery(join_blips(merge_same_kind(fill_gaps(apply_marks(raw, resolve_marks(marks))))))
        part = rows[:len(rows) * seed // 6]                      # different end points -> different current states
        history.append({"rows": [list(r) for r in rows], "marks": [list(m) for m in marks], "t0": t0, "t1": t1, "now": now, "segments": pack(segs),
                        "state_rows": len(part), "state": list(state_since(part))})
    hours = "YYNNFSMGHYYNNNYYMMSFYYNY"
    day = 1_795_000_000
    h = 3600                                 # before the day, over several blocks, overlapping, past its end
    emergencies = [Emergency(day - 5 * h, day + h // 3, "works"), Emergency(day + 3 * h, day + 6 * h + 600, "repair"),
                   Emergency(day + 5 * h, day + 8 * h, "emergency"), Emergency(day + 22 * h, day + 30 * h, "repair")]
    expected = add_emergencies(day_segments(day, hours), emergencies)
    return {"history": history, "schedule": {"day": day, "hours": hours, "segments": pack(day_segments(day, hours), False),
                                             "emergencies": [[e.start, e.end, e.kind] for e in emergencies],
                                             "expected": [[s.start, s.end, KIND[s.kind], s.note] for s in expected]}}


if __name__ == "__main__":
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(build(), separators=(",", ":")), "utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB)")
