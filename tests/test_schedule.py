"""Planned-outage schedule: parsing the page, hours -> segments, local storage, fetch errors."""
import json
import time

import pytest

from ecoflow_app import schedule
from ecoflow_app.power import outage_count
from ecoflow_app.storage import History

DAY = 1795212000          # unix midnight (Kyiv) of 2026-11-21, like the real page


def page(hours_41: dict, extra_days: dict | None = None) -> str:
    data = {str(DAY): {"GPV4.1": hours_41, "GPV1.1": {str(h): "yes" for h in range(1, 25)}}}
    data.update(extra_days or {})
    fact = {"data": data, "update": "21.11.2026 12:51", "today": DAY}
    return ("<html><script>var DisconSchedule = {}; DisconSchedule.fact = " + json.dumps(fact) +
            "; DisconSchedule.preset = {\"time_type\": {}};</script>Тест</html>")


HOURS = {str(h): "yes" for h in range(1, 25)}
HOURS.update({"1": "no", "2": "first", "11": "no", "12": "no", "13": "first", "20": "second", "21": "no", "22": "no",
              "23": "no", "24": "no"})        # the real group 4.1 data of 21.11.2026 12:51


def span(segs, kind):
    return [((s.start - DAY) / 3600, (s.end - DAY) / 3600) for s in segs if s.kind == kind]


def test_parse_page_extracts_groups_and_letters():
    d = schedule.parse_page(page(HOURS))
    assert d.update == "21.11.2026 12:51" and list(d.days) == [DAY]
    assert d.days[DAY]["4.1"] == "NFYYYYYYYYNNFYYYYYYSNNNN" and d.days[DAY]["1.1"] == "Y" * 24


def test_hours_become_half_hour_accurate_outages():
    letters = schedule.parse_page(page(HOURS)).days[DAY]["4.1"]
    segs = schedule.day_segments(DAY, letters)
    assert span(segs, "outage") == [(0, 1.5), (10, 12.5), (19.5, 24)]
    assert [s.kind for s in segs] == ["outage", "grid", "outage", "grid", "outage"]
    assert abs(schedule.seconds_of(segs, "outage") - 8.5 * 3600) < 1 and outage_count(segs) == 3


def test_possible_outages_are_their_own_kind():
    segs = schedule.day_segments(DAY, "Y" * 3 + "M" + "G" + "H" + "Y" * 18)       # maybe / maybe-first / maybe-second
    # hour 4 "maybe" (03:00-04:00) + hour 5 "mfirst" (04:00-04:30) merge; hour 6 "msecond" is 05:30-06:00
    assert span(segs, "maybe") == [(3, 4.5), (5.5, 6)]
    assert schedule.seconds_of(segs, "outage") == 0


def test_build_segments_fills_missing_days_with_nodata_and_merges_across_midnight():
    nxt = DAY + 86400
    days = {DAY: schedule.parse_page(page(HOURS)).days[DAY]["4.1"], nxt: "N" * 2 + "Y" * 22}
    segs = schedule.build_segments(days, DAY - 86400, nxt + 2 * 86400)
    assert segs[0].kind == "nodata" and (segs[0].start, segs[0].end) == (DAY - 86400, DAY)     # yesterday was not saved
    assert segs[-1].kind == "nodata" and segs[-1].end == nxt + 2 * 86400
    night = [s for s in segs if s.kind == "outage" and s.start == DAY + 19.5 * 3600][0]
    assert night.end == nxt + 2 * 3600                                                          # 19:30 -> 02:00 next day, one zone


def test_history_keeps_every_day_it_has_seen(tmp_path):
    h = History(tmp_path / "h.db")
    d = schedule.parse_page(page(HOURS))
    assert h.schedule_put("odesa", d.days, d.update) == 2                    # two groups saved
    got = h.schedule_days("odesa", "4.1", DAY, DAY + 86400)
    assert got == {DAY: "NFYYYYYYYYNNFYYYYYYSNNNN"}
    assert h.schedule_days("odesa", "4.1", DAY + 5 * 86400, DAY + 6 * 86400) == {}
    assert h.schedule_days("kyiv", "4.1", DAY, DAY + 86400) == {}            # other regions are kept apart
    later = {DAY: {"4.1": "Y" * 24}}
    h.schedule_put("odesa", later, "21.11.2026 18:00")                         # a revised schedule replaces the old one
    assert h.schedule_days("odesa", "4.1", DAY, DAY + 86400) == {DAY: "Y" * 24}


class FakeResp:
    def __init__(self, status, body):
        self.status_code, self.content = status, body.encode("utf-8")


class FakeSession:
    def __init__(self, status, body):
        self.resp, self.calls = FakeResp(status, body), []

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, headers))
        return self.resp


def test_fetch_ok_blocked_and_broken_pages():
    ok = schedule.fetch("odesa", FakeSession(200, page(HOURS)))
    assert ok.days[DAY]["4.1"].startswith("NF")
    sess = FakeSession(200, page(HOURS))
    schedule.fetch("odesa", sess)
    url, headers = sess.calls[0]
    assert url == "https://www.dtek-oem.com.ua/ua/shutdowns" and headers["Accept-Language"] == "uk"
    challenge = '<html><script src="/_Incapsula_Resource?SWJIYLWA=1"></script></html>'     # what the other DTEK sites answer
    with pytest.raises(schedule.ScheduleError, match="bot protection"):
        schedule.fetch("odesa", FakeSession(200, challenge))
    with pytest.raises(schedule.ScheduleError, match="HTTP 503"):
        schedule.fetch("odesa", FakeSession(503, ""))
    with pytest.raises(schedule.ScheduleError, match="Unknown region"):
        schedule.fetch("moon")
    assert isinstance(schedule.ScheduleError("x"), OSError)                    # so workers catch it with network errors


def test_groups_and_regions_listed():
    assert len(schedule.GROUPS) == 12 and schedule.GROUPS[0] == "1.1" and schedule.GROUPS[-1] == "6.2"
    assert "odesa" in schedule.REGIONS and time.time() > 0


# ---------------------------------------------------------------- emergency outages at one address
NONE = {"sub_type": "", "start_date": "", "end_date": "", "type": "", "sub_type_reason": ["GPV4.1"]}
REPAIR = {"sub_type": "Аварійні ремонтні роботи", "start_date": "20:30 21.11.2026", "end_date": "20:00 22.11.2026",
          "type": "2", "sub_type_reason": ["GPV3.1"]}
UTC2 = 7200


def test_house_answer_tells_the_kinds_of_outage_apart():
    def kind(reason, type_="2"):
        got = schedule.parse_house({"data": {"12": {**REPAIR, "sub_type": reason, "type": type_}}}, "12", UTC2).outage
        return got and got.kind
    assert kind("Аварійні ремонтні роботи") == "repair"
    assert kind("Екстренні відключення (Аварійне без застосування графіку погодинних відключень)") == "emergency"
    assert kind("Стабілізаційне відключення (Згідно графіку погодинних відключень)") is None      # it is in the schedule
    assert kind("Планові ремонтні роботи", "1") == "works"
    got = schedule.parse_house({"data": {"7": NONE, "12/А": REPAIR}}, " 12/a ", UTC2)              # Latin a, lower case
    assert got.outage == schedule.Emergency(DAY + int(20.5 * 3600), DAY + 86400 + 20 * 3600, "repair")
    assert got.groups == ["3.1"]
    assert schedule.parse_house({"data": {"7": NONE}}, "7", UTC2).outage is None
    for answer in ({"data": {"7": NONE}}, {"data": []}, {"result": False}):
        with pytest.raises(schedule.ScheduleError):
            schedule.parse_house(answer, "99", UTC2)


def test_names_are_matched_to_the_sites_spelling():
    names = ["вул. Академічна", "пров. Академічний", "вул. Нова", "вул. Новосельського"]
    assert schedule.find_name("академічна", names, "street") == "вул. Академічна"
    assert schedule.find_name("вул. Нова", names, "street") == "вул. Нова"
    assert schedule.find_name("Нова", names, "street") == "вул. Нова"                               # not Новосельського
    with pytest.raises(schedule.ScheduleError, match="Several"):
        schedule.find_name("Академічн", names, "street")
    with pytest.raises(schedule.ScheduleError, match="does not know"):
        schedule.find_name("Дерибасівська", names, "street")


def test_address_lookup_uses_the_pages_token_and_spelling():
    html = page(HOURS).replace("<script>", '<meta name="csrf-token" content="tok=="><script>DisconSchedule.streets = '
                               '{"м. Одеса": ["вул. Академічна"]};', 1)
    sess = FakeSession(200, html)
    data = schedule.fetch("odesa", sess)
    sent = {}

    def post(url, data=None, headers=None, timeout=None):
        sent.update(url=url, data=data, headers=headers)
        return FakeResp(200, json.dumps({"result": True, "data": {"6": REPAIR}}))
    sess.post = post
    got = schedule.fetch_house("odesa", data, ("Одеса", "Академічна", "6"), sess)
    assert got.outage.start == DAY + int(20.5 * 3600)
    assert sent["url"] == "https://www.dtek-oem.com.ua/ua/ajax" and sent["headers"]["X-CSRF-Token"] == "tok=="
    assert sent["data"]["data[0][value]"] == "м. Одеса" and sent["data"]["data[1][value]"] == "вул. Академічна"
    sess.post = lambda *a, **k: FakeResp(200, "<html>check</html>")
    with pytest.raises(schedule.ScheduleError, match="did not answer"):
        schedule.fetch_house("odesa", data, ("Одеса", "Академічна", "6"), sess)


def test_emergencies_cover_the_planned_timeline():
    segs = schedule.build_segments({DAY: "NN" + "Y" * 22}, DAY, DAY + 2 * 86400)
    h = 3600
    got = schedule.add_emergencies(segs, [schedule.Emergency(DAY + h, DAY + 26 * h, "repair")])
    assert [((s.start - DAY) / h, (s.end - DAY) / h, s.kind) for s in got] == \
        [(0, 1, "outage"), (1, 26, "emergency"), (26, 48, "nodata")]
    assert got[1].note == "Emergency repairs"
    two = schedule.add_emergencies(segs, [schedule.Emergency(DAY + 5 * h, DAY + 6 * h, "repair"),
                                          schedule.Emergency(DAY - 5 * h, DAY - h, "works")])
    assert [s.kind for s in two] == ["outage", "grid", "emergency", "grid", "nodata"]


def test_emergency_is_revised_closed_and_kept(tmp_path):
    h = History(tmp_path / "h.db")
    t = int(time.time())
    rows = lambda: [r[2:5] for r in h.emergency_rows(0)]
    first = schedule.Emergency(t - 3600, t + 3600, "repair")
    assert h.emergency_seen("odesa", "4.1", first, t)
    assert not h.emergency_seen("odesa", "4.1", first, t + 600)                    # nothing new: nothing to publish
    later = schedule.Emergency(t - 3600, t + 7200, "repair")
    assert h.emergency_seen("odesa", "4.1", later, t + 1200) and rows() == [(t - 3600, t + 7200, "repair")]
    assert h.emergency_seen("odesa", "4.1", None, t + 1800)                        # gone from the site: power is back
    assert rows() == [(t - 3600, t + 1800, "repair")]
    assert not h.emergency_seen("odesa", "4.1", None, t + 2400)
    assert h.emergency_seen("odesa", "4.1", schedule.Emergency(t + 3000, t + 9000, "emergency"), t + 3000)
    assert len(rows()) == 2
