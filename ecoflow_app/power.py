"""Power state (charging / discharging / fully charged) and mains-outage segments. Pure logic, no Qt."""
from __future__ import annotations

from dataclasses import dataclass, field, replace

GRID_MIN_AC_WATTS = 5          # legacy rows without a grid flag: mains present if AC input >= this
MAX_GAP = 180                  # seconds between samples before the time is "no data"
COVER_AFTER_SAMPLE = 60        # a sample alone is trusted for this long
BLIP_MAX = 120                 # a shorter block between two blocks of one kind is folded into them
# battery drain without mains, fitted to recorded outages: (output * DRAIN_FACTOR + IDLE_DRAIN_W) / WH_PER_PCT per hour
DRAIN_FACTOR = 1.1
IDLE_DRAIN_W = 25.0
WH_PER_PCT = 39.0
EVIDENCE_PCT = 3.0             # the battery only tells something if an outage over the whole gap would take this much
GRID_SAG_PCT = 2.0             # mains on both sides: a drop up to this is normal (a full battery drifts)


def state_of(soc: float, in_w: float, out_w: float, grid: bool, prev: str | None = None) -> str:
    """'charging' | 'discharging' | 'full' | 'ongrid'. `prev` adds hysteresis so values near a threshold don't flicker."""
    net = in_w - out_w
    if not grid:
        return "charging" if net > 3 else "discharging"     # no mains: only solar can charge
    if soc >= 99.5 or (prev == "full" and soc >= 98):
        return "full" if net >= -3 else "discharging"
    if net > 3 or (prev == "charging" and net > 0):
        return "charging"
    if net < -3:
        return "discharging"
    return "ongrid"


def input_breakdown(in_w: float, out_w: float) -> tuple[float, float, float]:
    """Split the input power while on grid: (charging, usage, total). E.g. 815 W in, 515 W load -> 300 W charging + 515 W usage."""
    usage = min(max(out_w, 0.0), max(in_w, 0.0))
    return max(0.0, in_w - usage), usage, max(in_w, 0.0)


def row_grid(row: tuple) -> bool:
    """grid flag of a history row (ts, soc, in, out, ac_in, ac_out, limit, temp, grid)."""
    g = row[8] if len(row) > 8 else None
    if g is None:
        return (row[4] or 0) >= GRID_MIN_AC_WATTS
    return bool(g)


STALE_REPLAY_GAP = 600      # a source silent this long, then reporting its old state again, is suspect
STALE_SOC_TOL = 0.3          # "same state as before the silence": battery level within this many points
STALE_CONTRADICTION = 5      # another install recorded a level this far away (or the other mains state) in between


def drop_stale_samples(rows: list[tuple]) -> list[tuple]:
    """Remove samples that replay an old state. After a sleep/reconnect an install can record its last known reading
    (same level, limit and mains state as before it went silent) stamped with the current time. It is dropped when
    another install recorded something clearly different while this one was silent - a battery does not return to
    exactly the same level after a recharge or a discharge. Rows: (ts, soc, in, out, ac_in, ac_out, limit, temp, grid[, src]).
    Without a second install there is nothing to compare with, so nothing is dropped."""
    def src(r):
        return r[9] if len(r) > 9 else None
    if len({src(r) for r in rows}) < 2:
        return rows
    last: dict = {}            # src -> last row seen (kept or dropped, to measure the silence correctly)
    drop: set[int] = set()
    replay: dict = {}          # src -> the old row whose state is currently being replayed
    for i, r in enumerate(rows):
        s = src(r)
        p = last.get(s)
        last[s] = r
        if p is None or r[1] is None or p[1] is None:
            continue
        same = abs(r[1] - p[1]) <= STALE_SOC_TOL and r[6] == p[6] and row_grid(r) == row_grid(p)
        if s in replay:                                             # already inside a replayed burst
            ref = replay[s]
            if r[0] - p[0] <= MAX_GAP and abs(r[1] - ref[1]) <= STALE_SOC_TOL and row_grid(r) == row_grid(ref):
                drop.add(i)
                continue
            del replay[s]
        if r[0] - p[0] < STALE_REPLAY_GAP or not same:
            continue
        other = next((o for o in reversed(rows[:i]) if src(o) != s and o[0] > p[0]), None)
        if other is not None and other[1] is not None and (
                abs(other[1] - r[1]) > STALE_CONTRADICTION or row_grid(other) != row_grid(r)):
            drop.add(i)
            replay[s] = p
    return [r for i, r in enumerate(rows) if i not in drop]


def state_since(rows: list[tuple]) -> tuple[str | None, float | None]:
    """Walk history rows (ascending) and return (current state, timestamp the current run started)."""
    prev, since = None, None
    for r in rows:
        s = state_of(r[1] or 0, r[2] or 0, r[3] or 0, row_grid(r), prev)
        if s != prev:
            prev, since = s, r[0]
    return prev, since


@dataclass
class Segment:
    start: float
    end: float
    kind: str            # 'grid' | 'outage' | 'nodata'
    out_kwh: float = 0.0
    in_kwh: float = 0.0
    est_spans: list = field(default_factory=list)   # [(start, end)] parts estimated from neighbouring data
    note: str = ""      # display title override, e.g. why there is no data (expected-outage chart)
    detail: str = ""    # longer explanation for the hover bubble
    soc_start: float | None = None   # battery level at the start / end of the segment (None = unknown)
    soc_end: float | None = None
    gap_from: float | None = None    # level the previous block ended at when this block really started higher (unrecorded recharge)
    manual_spans: list = field(default_factory=list)   # [(start, end)] parts without data that the user marked by hand

    @property
    def guessed(self) -> bool:
        return bool(self.est_spans)

    def battery(self, short: bool = False) -> str:
        """'Battery 17% -> 23%' (or 'Battery 54% (steady)'), '' when unknown."""
        if self.soc_start is None or self.soc_end is None:
            return ""
        a, b = round(self.soc_start), round(self.soc_end)
        tilde = "~" if self.guessed or self.manual_spans else ""      # never measured
        if a == b:
            return f"{tilde}{a}%" if short else f"Battery {tilde}{a}% (steady)"
        arrow = "→"
        return f"{tilde}{a}{arrow}{b}%" if short else f"Battery {tilde}{a}% {arrow} {b}%"

    def start_estimated(self) -> bool:
        """True when the first moment of the block is not backed by a real sample."""
        return any(a <= self.start + 1 for a, _ in self.est_spans + self.manual_spans)

    def end_estimated(self) -> bool:
        return any(b >= self.end - 1 for _, b in self.est_spans + self.manual_spans)

    @property
    def est_seconds(self) -> float:
        return sum(b - a for a, b in self.est_spans)

    @property
    def manual_seconds(self) -> float:
        return sum(b - a for a, b in self.manual_spans)

    @property
    def seconds(self) -> float:
        return self.end - self.start


def _lerp(t0: float, t1: float, v0, v1, t):
    """Value at time t on the line (t0, v0)-(t1, v1); None when a value is missing."""
    if v0 is None or v1 is None:
        return None
    if t1 <= t0:
        return float(v0)
    return float(v0) + (float(v1) - float(v0)) * (t - t0) / (t1 - t0)


def grid_segments(rows: list[tuple], t0: float, t1: float, now: float | None = None) -> list[Segment]:
    """Cover [t0, min(t1, now)] with segments: mains present, outage, or no data (app not running / offline)."""
    end_limit = t1 if now is None else min(t1, now)
    if end_limit <= t0:
        return []
    raw: list[Segment] = []
    for i, r in enumerate(rows):
        ts = r[0]
        nxt = rows[i + 1][0] if i + 1 < len(rows) else None
        kind = "grid" if row_grid(r) else "outage"
        if nxt is not None and nxt - ts <= MAX_GAP:
            seg_end = nxt                                   # continuous recording
        elif nxt is None and now is not None and now - ts <= MAX_GAP:
            seg_end = now                                   # latest state, still current
        else:
            seg_end = ts + COVER_AFTER_SAMPLE               # recording stopped: trust the sample briefly, then no data
        a, b = max(ts, t0), min(seg_end, end_limit)
        if b <= a:
            continue
        dt = b - a
        soc0 = r[1]
        soc1 = rows[i + 1][1] if (nxt is not None and seg_end == nxt) else soc0
        raw.append(Segment(a, b, kind, (r[3] or 0) * dt / 3.6e6, (r[2] or 0) * dt / 3.6e6,
                           soc_start=_lerp(r[0], seg_end, soc0, soc1, a), soc_end=_lerp(r[0], seg_end, soc0, soc1, b)))
    out: list[Segment] = []
    cursor = t0
    for s in raw:
        if s.start - cursor > 1:
            out.append(Segment(cursor, s.start, "nodata"))
        if out and out[-1].kind == s.kind and abs(out[-1].end - s.start) <= 1:
            last = out[-1]
            last.end = s.end
            last.out_kwh += s.out_kwh
            last.in_kwh += s.in_kwh
            last.soc_end = s.soc_end if s.soc_end is not None else last.soc_end
        else:
            out.append(s)
        cursor = max(cursor, s.end)
    if end_limit - cursor > 1:
        out.append(Segment(cursor, end_limit, "nodata"))
    return out


MARK_KINDS = ("grid", "outage", "clear")


def resolve_marks(marks: list[tuple]) -> list[tuple[float, float, str]]:
    """Manual marks (start, end, kind, made at, made by) -> non-overlapping (start, end, 'grid'|'outage'), sorted.
    Where marks overlap the newest one wins; a 'clear' mark removes what was there."""
    out: list[tuple[float, float, str]] = []
    for a, b, kind, *_ in sorted(marks, key=lambda m: (m[3], m[4], m[0])):
        kept = []
        for x, y, k in out:
            if y <= a or x >= b:
                kept.append((x, y, k))
                continue
            if x < a:
                kept.append((x, a, k))
            if y > b:
                kept.append((b, y, k))
        if kind != "clear":
            kept.append((a, b, kind))
        out = kept
    return sorted(out)


def apply_marks(segs: list[Segment], marks: list[tuple[float, float, str]]) -> list[Segment]:
    """Give the marked parts of 'no data' stretches the kind the user chose (recorded data always wins). Run it between
    grid_segments and fill_gaps. `marks` come from resolve_marks. Battery levels are drawn from the data on both sides,
    energy from the average power of a neighbour of the same kind (unknown = 0)."""
    out: list[Segment] = []
    for i, s in enumerate(segs):
        if s.kind != "nodata":
            out.append(s)
            continue
        prev = next((x for x in reversed(segs[:i]) if x.kind != "nodata"), None)
        nxt = next((x for x in segs[i + 1:] if x.kind != "nodata"), None)
        s0 = prev.soc_end if prev else None
        s1 = nxt.soc_start if nxt else s0
        cursor = s.start
        for a, b, kind in marks:
            a, b = max(a, s.start), min(b, s.end)
            if b <= a:
                continue
            if a > cursor:
                out.append(Segment(cursor, a, "nodata"))
            src = next((x for x in (prev, nxt) if x is not None and x.kind == kind), None)
            ow, iw = _avg_watts(src) if src else (0.0, 0.0)
            end_level = s1
            if kind == "outage" and s0 is not None and s1 is not None:
                end_level = min(s0, s1)
            out.append(Segment(a, b, kind, ow * (b - a) / 3.6e6, iw * (b - a) / 3.6e6, manual_spans=[(a, b)],
                               soc_start=_lerp(s.start, s.end, s0, end_level, a),
                               soc_end=_lerp(s.start, s.end, s0, end_level, b)))
            cursor = b
        if s.end > cursor:
            out.append(Segment(cursor, s.end, "nodata"))
    return out


def outage_seconds(segments: list[Segment], only_guessed: bool = False) -> float:
    return sum((s.est_seconds if only_guessed else s.seconds) for s in segments if s.kind == "outage")


def outage_count(segments: list[Segment]) -> int:
    """Number of separate outages (a real part and an estimated part touching each other count once)."""
    n, inside = 0, False
    for s in segments:
        if s.kind == "outage":
            n += 0 if inside else 1
            inside = True
        else:
            inside = False
    return n


def _avg_watts(seg: Segment) -> tuple[float, float]:
    if seg.seconds <= 0:
        return 0.0, 0.0
    return seg.out_kwh * 3.6e6 / seg.seconds, seg.in_kwh * 3.6e6 / seg.seconds


def outage_by_battery(start: float, end: float, prev: Segment, nxt: Segment) -> float | None:
    """When did the mains fail inside an unrecorded stretch that followed mains, judged by how far the battery fell?
    Returns the time the outage began (`end` = there was none), or None when the battery cannot tell and the
    neighbours decide. The outage always reaches the end of the gap: it either continues into the recorded outage
    after it, or ended just before the readings resumed, as the battery had not been recharged yet. After a recorded
    outage the battery is no help: had the power come back early, it would have charged."""
    if prev.kind != "grid" or prev.soc_end is None or nxt.soc_start is None:
        return None
    sides = [nxt] if nxt.kind == "outage" else [prev, nxt]
    load = sum(_avg_watts(x)[0] for x in sides) / len(sides)
    per_hour = (load * DRAIN_FACTOR + IDLE_DRAIN_W) / WH_PER_PCT          # percent
    if (end - start) / 3600 * per_hour < EVIDENCE_PCT:
        return None
    drop = prev.soc_end - nxt.soc_start
    if drop < -1 or (nxt.kind == "grid" and drop <= GRID_SAG_PCT):       # recharged, or an ordinary sag on mains
        return None
    return end - min(end - start, max(0.0, drop) / per_hour * 3600)


def _split_gap(gap: Segment, began: float, prev: Segment, nxt: Segment) -> list[Segment]:
    """Estimated blocks for a gap after mains in which the outage began at `began`."""
    if began - gap.start <= 1:
        began = gap.start
    elif gap.end - began <= 1:
        began = gap.end
    out = []
    low = min(prev.soc_end, nxt.soc_start)
    if began > gap.start:
        ow, iw = _avg_watts(prev)
        a, b = gap.start, began
        out.append(Segment(a, b, "grid", ow * (b - a) / 3.6e6, iw * (b - a) / 3.6e6, [(a, b)],
                           soc_start=prev.soc_end, soc_end=prev.soc_end if began < gap.end else nxt.soc_start))
    if began < gap.end:
        load = _avg_watts(nxt if nxt.kind == "outage" else prev)[0]
        a, b = began, gap.end
        out.append(Segment(a, b, "outage", load * (b - a) / 3.6e6, 0.0, [(a, b)], soc_start=prev.soc_end, soc_end=low))
    return out


def fill_gaps(segs: list[Segment], trailing_max: float = 7200) -> list[Segment]:
    """Replace 'nodata' stretches by an estimate from the neighbouring parts that have data. Where the battery level
    tells how long the mains was off (outage_by_battery), that decides. Otherwise:
    same kind on both sides -> that kind; mains vs outage -> the outage fills the gap; a short trailing gap
    (unit offline for a moment) -> last known kind. Leading gaps stay unknown. Estimated parts carry guessed=True
    and the neighbour's average power, so energy figures are estimates too."""
    out: list[Segment] = []
    for i, s in enumerate(segs):
        if s.kind != "nodata":
            out.append(s)
            continue
        prev = next((x for x in reversed(segs[:i]) if x.kind != "nodata"), None)
        nxt = next((x for x in segs[i + 1:] if x.kind != "nodata"), None)
        parts: list[tuple[float, float, Segment]] = []
        began = outage_by_battery(s.start, s.end, prev, nxt) if prev and nxt else None
        if began is not None:
            out.extend(_split_gap(s, began, prev, nxt))
            continue
        if prev and nxt:
            # same kind on both sides -> that kind. Mains on one side and an outage on the other: the outage
            # fills the whole gap (power drops at once when mains fail; it only ends when data resumes).
            src = prev if (prev.kind == nxt.kind or prev.kind == "outage") else nxt
            parts = [(s.start, s.end, src)]
        elif prev and s.seconds <= trailing_max:
            parts = [(s.start, s.end, prev)]
        if not parts:
            out.append(s)
            continue
        for a, b, src in parts:
            ow, iw = _avg_watts(src)
            s0 = prev.soc_end if prev else None
            s1 = nxt.soc_start if nxt else s0
            if src.kind == "outage" and s0 is not None and s1 is not None:
                s1 = min(s0, s1)      # no mains: the battery can only go down (the next part may already be recharged)
            out.append(Segment(a, b, src.kind, ow * (b - a) / 3.6e6, iw * (b - a) / 3.6e6, [(a, b)],
                               soc_start=s0, soc_end=s1))
    return out


def link_battery(segs: list[Segment]) -> list[Segment]:
    """Chain battery levels across touching blocks WITHOUT overriding measured values.
    Real samples always win. A block start is taken from the previous block only when that start is itself an
    estimate (a filled gap). When a block really starts higher than the previous one ended, the app was not
    recording while mains recharged the unit: the real value stays and the old level goes to `gap_from`."""
    for prev, cur in zip(segs, segs[1:]):
        if prev.kind == "nodata" or cur.kind == "nodata" or abs(cur.start - prev.end) > 1 or prev.soc_end is None:
            continue
        if cur.soc_start is None or cur.start_estimated():
            cur.soc_start = prev.soc_end
        elif cur.soc_start - prev.soc_end >= 2:
            cur.gap_from = prev.soc_end
        if cur.kind == "outage" and cur.end_estimated() and cur.soc_end is not None and cur.soc_start is not None:
            cur.soc_end = min(cur.soc_end, cur.soc_start)       # no mains: an estimated end cannot be above the start
    return segs


def join_blips(segs: list[Segment]) -> list[Segment]:
    """Make one block of two same-kind blocks that only a very short one separates (a flicker of the mains, or a stray
    sample of another device after sleeping): on a graph it is too thin to see and just splits the block. Takes and
    returns merged segments. A short block at either end (an outage that just started) and marked time stay."""
    segs = list(segs)
    for i in range(1, len(segs) - 1):
        a, s, b = segs[i - 1], segs[i], segs[i + 1]
        if (s.seconds < BLIP_MAX and not s.manual_spans and s.kind != "nodata" and a.kind == b.kind != "nodata"
                and a.kind != s.kind and abs(s.start - a.end) <= 1 and abs(b.start - s.end) <= 1):
            segs[i] = replace(s, kind=a.kind, soc_start=a.soc_end, soc_end=b.soc_start)   # its own level may be stray
    return merge_same_kind(segs)


def slice_segments(segs: list[Segment], t0: float, t1: float) -> list[Segment]:
    """Clip segments to [t0, t1] (energy scaled by the kept fraction)."""
    out = []
    for s in segs:
        a, b = max(s.start, t0), min(s.end, t1)
        if b <= a:
            continue
        f = (b - a) / s.seconds if s.seconds > 0 else 0.0
        spans = [(max(x, t0), min(y, t1)) for x, y in s.est_spans if min(y, t1) > max(x, t0)]
        manual = [(max(x, t0), min(y, t1)) for x, y in s.manual_spans if min(y, t1) > max(x, t0)]
        out.append(Segment(a, b, s.kind, s.out_kwh * f, s.in_kwh * f, spans,
                           soc_start=_lerp(s.start, s.end, s.soc_start, s.soc_end, a),
                           soc_end=_lerp(s.start, s.end, s.soc_start, s.soc_end, b),
                           gap_from=s.gap_from if a <= s.start else None, manual_spans=manual,
                           note=s.note, detail=s.detail))
    return out


def merge_same_kind(segs: list[Segment]) -> list[Segment]:
    """Join touching segments of the same kind into one zone (real + estimated parts together)."""
    out: list[Segment] = []
    for s in segs:
        if out and out[-1].kind == s.kind and abs(out[-1].end - s.start) <= 1:
            last = out[-1]
            last.end = s.end
            last.out_kwh += s.out_kwh
            last.in_kwh += s.in_kwh
            last.est_spans = last.est_spans + list(s.est_spans)
            last.manual_spans = last.manual_spans + list(s.manual_spans)
            last.soc_end = s.soc_end if s.soc_end is not None else last.soc_end
        else:
            out.append(Segment(s.start, s.end, s.kind, s.out_kwh, s.in_kwh, list(s.est_spans),
                               soc_start=s.soc_start, soc_end=s.soc_end, gap_from=s.gap_from,
                               manual_spans=list(s.manual_spans)))
    return out
