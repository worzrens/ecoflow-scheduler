from datetime import datetime

from ecoflow_app.power import Segment, grid_segments, outage_seconds, state_of, state_since
from ecoflow_app.util import soc_color


def test_state_of():
    assert state_of(99.9, 258, 244, True) == "full"
    assert state_of(80, 900, 300, True) == "charging"
    assert state_of(80, 0, 256, False) == "discharging"          # outage
    assert state_of(60, 300, 600, True) == "discharging"         # limit below load: battery helps
    assert state_of(60, 300, 298, True) == "ongrid"
    assert state_of(50, 200, 100, False) == "charging"           # solar only


def test_state_hysteresis_no_flicker():
    prev = "full"
    for soc in (99.4, 99.6, 99.3, 99.45):
        prev = state_of(soc, 258, 250, True, prev)
        assert prev == "full"
    assert state_of(97, 258, 250, True, "full") != "full"        # really left full
    prev = "charging"
    assert state_of(80, 302, 300, True, prev) == "charging"      # tiny net, stays charging
    assert state_of(80, 302, 300, True, None) == "ongrid"


def test_soc_color_gradient():
    assert soc_color(100) == soc_color(80) == "#2ee68a"            # green
    assert soc_color(5) == soc_color(0) == "#ef4444"               # red
    assert soc_color(45) == "#facc15"                              # yellow
    assert soc_color(25) == "#fb923c"                              # orange
    assert soc_color(35) not in ("#facc15", "#fb923c")             # blended between


def row(ts, grid, soc=80, in_w=100, out_w=100):
    return (ts, soc, in_w, out_w, in_w, out_w, 300, 28, grid)


def test_state_since_finds_start_of_current_run():
    rows = [row(100, 1, 100, 258, 250), row(130, 1, 100, 258, 250), row(160, 0, 99, 0, 250), row(190, 0, 98, 0, 250),
            row(220, 0, 98, 0, 250)]
    s, since = state_since(rows)
    assert s == "discharging" and since == 160


def test_legacy_rows_without_grid_flag_use_ac_input():
    rows = [(100, 90, 250, 250, 250, 250, 300, 28, None), (130, 90, 0, 250, 0, 250, 300, 28, None)]
    segs = grid_segments(rows, 100, 190, now=190)
    assert [s.kind for s in segs][:2] == ["grid", "outage"]


def test_segments_cover_range_with_outage_and_gap():
    # samples every 30 s: mains until 300, outage 300..600, then app off until 2000, mains again 2000..2090
    rows = [row(t, 1) for t in range(0, 300, 30)] + [row(t, 0, out_w=200) for t in range(300, 600, 30)] \
        + [row(600, 1)] + [row(t, 1) for t in range(2000, 2100, 30)]
    segs = grid_segments(rows, 0, 2100, now=5000)
    kinds = [s.kind for s in segs]
    assert kinds == ["grid", "outage", "grid", "nodata", "grid"], kinds
    assert segs[0].start == 0 and segs[1].start == 300 and segs[1].end == 600
    assert abs(outage_seconds(segs) - 300) < 1
    # energy: 200 W for 300 s = 16.67 Wh
    assert abs(segs[1].out_kwh - 200 * 300 / 3.6e6) < 1e-6
    # no holes: consecutive segments touch
    for a, b in zip(segs, segs[1:]):
        assert abs(a.end - b.start) <= 1


def test_ongoing_state_extends_to_now_only_if_recent():
    rows = [row(0, 0), row(30, 0)]
    assert grid_segments(rows, 0, 1000, now=60)[-1].kind == "outage"      # fresh: outage continues to now
    stale = grid_segments(rows, 0, 1000, now=900)
    assert stale[-1].kind == "nodata" and stale[0].kind == "outage"


def test_fill_gaps_estimates_from_neighbours():
    from ecoflow_app.power import fill_gaps, outage_count, slice_segments
    # grid 0-300, no data 300-900, grid 900-1000
    segs = [Segment(0, 300, "grid", 0.3, 0.3), Segment(300, 900, "nodata"), Segment(900, 1000, "grid", 0.1, 0.1)]
    out = fill_gaps(segs)
    assert [s.kind for s in out] == ["grid", "grid", "grid"] and out[1].guessed and not out[0].guessed
    assert out[1].out_kwh > 0                                   # estimated energy from neighbouring average power
    # mains before, outage after: power failed right after the last data -> the outage fills the whole gap
    segs = [Segment(0, 300, "grid"), Segment(300, 900, "nodata"), Segment(900, 1000, "outage")]
    out = fill_gaps(segs)
    assert [(s.kind, s.guessed) for s in out] == [("grid", False), ("outage", True), ("outage", False)]
    assert outage_count(out) == 1                               # estimated + real outage touch -> one outage
    assert abs(outage_seconds(out) - 700) < 1 and abs(outage_seconds(out, only_guessed=True) - 600) < 1
    # outage before, mains after: outage lasts until data resumes
    out = fill_gaps([Segment(0, 300, "outage"), Segment(300, 900, "nodata"), Segment(900, 1000, "grid")])
    assert [s.kind for s in out] == ["outage", "outage", "grid"]


def test_fill_gaps_leading_gap_and_long_trailing_gap_stay_unknown():
    from ecoflow_app.power import fill_gaps
    segs = [Segment(0, 500, "nodata"), Segment(500, 600, "grid"), Segment(600, 600 + 4 * 3600, "nodata")]
    out = fill_gaps(segs)
    assert out[0].kind == "nodata" and out[-1].kind == "nodata"     # nothing to extrapolate from / gap too long
    short = fill_gaps([Segment(0, 100, "outage"), Segment(100, 1000, "nodata")])
    assert short[-1].kind == "outage" and short[-1].guessed          # unit offline for a moment: keep last state


def test_slice_segments_scales_energy():
    from ecoflow_app.power import slice_segments
    s = [Segment(0, 1000, "grid", 1.0, 2.0)]
    a, = slice_segments(s, 250, 750)
    assert (a.start, a.end) == (250, 750) and abs(a.out_kwh - 0.5) < 1e-9 and abs(a.in_kwh - 1.0) < 1e-9


def test_merge_same_kind_combines_real_and_estimated():
    from ecoflow_app.power import fill_gaps, merge_same_kind, outage_count, slice_segments
    segs = [Segment(0, 1000, "grid", 1.0, 1.0), Segment(1000, 1600, "nodata"), Segment(1600, 2000, "grid", 0.4, 0.4)]
    merged = merge_same_kind(fill_gaps(segs))
    assert len(merged) == 1 and merged[0].kind == "grid"
    z = merged[0]
    assert (z.start, z.end) == (0, 2000) and abs(z.est_seconds - 600) < 1 and z.seconds == 2000
    part = slice_segments(merged, 900, 1300)[0]                       # estimated span is clipped with the slice
    assert abs(part.est_seconds - 300) < 1 and part.seconds == 400
    out = merge_same_kind([Segment(0, 100, "outage"), Segment(100, 200, "outage", est_spans=[(100, 200)]),
                           Segment(200, 300, "grid")])
    assert [s.kind for s in out] == ["outage", "grid"] and outage_count(out) == 1 and out[0].est_seconds == 100


def test_input_breakdown_matches_the_ecoflow_example():
    from ecoflow_app.power import input_breakdown
    assert input_breakdown(815, 515) == (300, 515, 815)       # 815 W total = 515 W usage + 300 W charging
    assert input_breakdown(307, 310) == (0, 307, 307)         # full battery, pass-through: nothing charging
    assert input_breakdown(0, 250) == (0, 0, 0)               # no input


def test_segments_track_battery_change():
    from ecoflow_app.power import slice_segments
    rows = [row(0, True, soc=17), row(60, True, soc=20), row(120, True, soc=23),     # charging on mains
            row(180, False, soc=80), row(240, False, soc=70), row(300, False, soc=60)]  # outage, battery drops
    segs = grid_segments(rows, 0, 300, now=300)
    g, o = segs[0], segs[-1]
    assert (g.kind, round(g.soc_start), round(g.soc_end)) == ("grid", 17, 80)
    assert o.kind == "outage" and round(o.soc_start) == 80 and round(o.soc_end) == 60
    assert o.battery() == "Battery 80% → 60%" and o.battery(True) == "80→60%"
    half = slice_segments([o], 210, 270)[0]
    assert round(half.soc_start) == 75 and round(half.soc_end) == 65
    steady = grid_segments([row(0, True, soc=100), row(60, True, soc=100)], 0, 60, now=60)[0]
    assert steady.battery() == "Battery 100% (steady)"


def test_outage_battery_never_rises_across_an_estimated_gap():
    from ecoflow_app.power import fill_gaps, merge_same_kind
    # outage 73% -> 36%, app off for two hours (mains came back and recharged to 81%), then mains
    rows = [row(0, False, soc=73), row(600, False, soc=50), row(1200, False, soc=36),
            row(8400, True, soc=81), row(9000, True, soc=82)]
    segs = merge_same_kind(fill_gaps(grid_segments(rows, 0, 9000, now=9000)))
    o = segs[0]
    assert o.kind == "outage" and round(o.soc_start) == 73 and round(o.soc_end) == 36, (o.soc_start, o.soc_end)


def test_measured_battery_is_never_overwritten_by_the_previous_block():
    from ecoflow_app.power import fill_gaps, link_battery, merge_same_kind
    rows = [row(t, False, soc=73 - t / 40) for t in range(0, 1200, 30)]                 # outage 73 -> ~43
    rows += [row(t, True, soc=81 + (t - 8400) / 100) for t in range(8400, 9000, 30)]     # app was off in between
    segs = link_battery(merge_same_kind(fill_gaps(grid_segments(rows, 0, 9000, now=9030))))
    o, g = segs
    assert (o.kind, g.kind) == ("outage", "grid")
    assert round(o.soc_start) == 73 and round(o.soc_end) <= 44
    assert round(g.soc_start) == 81 and round(g.soc_end) >= 86          # real start kept, not 43
    assert round(g.gap_from) == round(o.soc_end)                        # the unrecorded recharge is flagged


def test_green_100_then_estimated_outage_then_green_100():
    from ecoflow_app.power import fill_gaps, link_battery, merge_same_kind
    # mains at 100%, app off, real outage samples down to 28%, app off again (mains back, recharged), mains at 100%
    rows = [row(t, True, soc=100) for t in range(0, 600, 30)]
    rows += [row(t, False, soc=90 - (t - 4000) / 30) for t in range(4000, 5800, 30)]
    rows += [row(t, True, soc=100) for t in range(20000, 20600, 30)]
    segs = link_battery(merge_same_kind(fill_gaps(grid_segments(rows, 0, 20600, now=20630))))
    g1, o, g2 = segs
    assert (g1.kind, o.kind, g2.kind) == ("grid", "outage", "grid")
    assert round(g1.soc_end) == 100 and round(g2.soc_start) == 100 and round(g2.soc_end) == 100
    assert g2.battery(True) == "100%"                                    # shown as steady 100%, never "28->100"
    assert o.soc_end <= o.soc_start and o.guessed


def test_replayed_old_state_is_dropped_when_another_install_contradicts_it():
    from ecoflow_app.power import drop_stale_samples, fill_gaps, merge_same_kind
    def r(ts, grid, soc, src):
        return row(ts, grid, soc=soc) + (src,)
    rows = [r(0, False, 27.91, "pc2"),                                   # pc2: last reading of an outage, then it sleeps
            *[r(t, True, 99.6, "pc1") for t in range(1000, 7000, 60)],   # pc1: mains present, battery full
            r(7300, False, 27.89, "pc2"),                                # pc2 wakes up and replays its old state
            *[r(t, True, 99.5, "pc1") for t in range(7320, 9000, 60)],
            r(20000, True, 99.1, "pc2")]                                 # pc2 really back
    kept = drop_stale_samples(rows)
    assert (7300, 27.89) not in [(x[0], x[1]) for x in kept] and len(kept) == len(rows) - 1
    segs = merge_same_kind(fill_gaps(grid_segments(kept, 1000, 9000, now=9000)))
    assert [s.kind for s in segs] == ["grid"]                            # no phantom outage


def test_stale_filter_leaves_genuine_data_alone():
    from ecoflow_app.power import drop_stale_samples
    def r(ts, grid, soc, src):
        return row(ts, grid, soc=soc) + (src,)
    one_install = [r(0, False, 28, "pc2"), r(7300, False, 28, "pc2")]
    assert drop_stale_samples(one_install) == one_install               # nothing to compare with
    changed = [r(0, False, 28, "pc2"), r(3000, True, 99, "pc1"), r(7300, True, 99, "pc2")]
    assert drop_stale_samples(changed) == changed                       # level really moved: a normal wake-up
    agree = [r(0, True, 99, "pc2"), r(3000, True, 99, "pc1"), r(7300, True, 99, "pc2")]
    assert drop_stale_samples(agree) == agree                           # same state AND the other install agrees


def test_a_blip_between_two_blocks_of_one_kind_joins_them():
    from ecoflow_app.power import Segment, join_blips
    def seg(a, b, kind, **kw):
        return Segment(a, b, kind, **kw)
    out = join_blips([seg(0, 1000, "grid", soc_end=98), seg(1000, 1030, "outage", soc_start=60, soc_end=60),
                      seg(1030, 2000, "grid", soc_start=97, soc_end=99)])
    assert [(s.kind, s.start, s.end, s.soc_end) for s in out] == [("grid", 0, 2000, 99)]
    kept = [seg(0, 1000, "grid"), seg(1000, 1200, "outage"), seg(1200, 2000, "grid"),    # long enough to matter
            seg(2000, 2030, "outage")]                                                  # an outage that just began
    assert [s.kind for s in join_blips(kept)] == ["grid", "outage", "grid", "outage"]
    marked = [seg(0, 100, "grid"), seg(100, 130, "outage", manual_spans=[(100, 130)]), seg(130, 400, "grid")]
    assert len(join_blips(marked)) == 3                                                 # what the user said stays


def _night(before_grid, after_grid, soc_before, soc_after, hours=8.8, load=190.0):
    """A recorded block, an unrecorded night and another recorded block, estimated."""
    from ecoflow_app.power import Segment, fill_gaps
    gap_end = 600 + hours * 3600
    def seg(a, b, grid, soc):
        return Segment(a, b, "grid" if grid else "outage", load * (b - a) / 3.6e6, soc_start=soc, soc_end=soc)
    return fill_gaps([seg(0, 600, before_grid, soc_before), Segment(600, gap_end, "nodata"),
                      seg(gap_end, gap_end + 600, after_grid, soc_after)])[1:-1], gap_end


DRAIN_190 = (190 * 1.1 + 25) / 39            # percent per hour at 190 W


def test_battery_drop_dates_an_unrecorded_outage_just_before_power_returned():
    est, end = _night(True, True, 99.6, 94.4)                     # 5.2 % at 190 W = about 52 minutes
    assert [s.kind for s in est] == ["grid", "outage"]
    out = est[1]
    assert out.end == end and abs(out.seconds - 5.2 / DRAIN_190 * 3600) < 1 and 2900 < out.seconds < 3300
    assert (out.soc_start, out.soc_end) == (99.6, 94.4) and out.guessed
    assert abs(out.out_kwh - 190 * out.seconds / 3.6e6) < 1e-6


def test_battery_drop_dates_the_start_of_an_outage_that_was_recorded_later():
    est, end = _night(True, False, 99.6, 94.4)
    assert [s.kind for s in est] == ["grid", "outage"] and est[1].end == end and est[1].seconds < 3600
    est, _ = _night(True, False, 99, 99)                          # nothing drained: the outage had only just begun
    assert [s.kind for s in est] == ["grid"]


def test_battery_that_says_nothing_leaves_it_to_the_neighbours():
    assert [s.kind for s in _night(True, True, 99, 98)[0]] == ["grid"]              # ordinary sag on mains
    assert [s.kind for s in _night(True, False, 60, 90)[0]] == ["outage"]           # recharged in between
    assert [s.kind for s in _night(True, False, 99, 98, hours=0.3)[0]] == ["outage"]    # too short to tell
    assert [s.kind for s in _night(False, True, 80, 70)[0]] == ["outage"]  # after an outage: no early return assumed
    full, _ = _night(True, False, 99, 30)                                           # drained for the whole gap
    assert [s.kind for s in full] == ["outage"] and full[0].start == 600
