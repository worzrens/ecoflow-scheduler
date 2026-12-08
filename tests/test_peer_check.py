"""A limit changed by another device is not overridden before looking at what that device published."""
import time

from PySide6.QtCore import QCoreApplication

from ecoflow_app import engine as engine_mod
from ecoflow_app.api import Telemetry
from ecoflow_app.rules import Dynamic, RulesConfig, Temporary


class Unit:
    """One DELTA shared by several controllers."""

    def __init__(self, limit):
        self.limit, self.log = limit, []

    def client(self, name):
        unit = self

        class Client:
            def set_ac_limit(self, w):
                unit.limit = w
                unit.log.append((name, w))
                return True
        return Client()


def device(unit, name, watts=300, can_ask=True):
    QCoreApplication.instance() or QCoreApplication([])
    rules = RulesConfig(automation_enabled=True, default_watts=watts, schedule=[], dynamic=Dynamic(enabled=False))
    eng = engine_mod.RuleEngine(unit.client(name), rules)
    eng.asked = 0

    def ask():
        eng.asked += 1
        return can_ask
    eng.ask_others = ask
    return eng


def read(eng, unit):
    eng.on_telemetry(Telemetry(time.time(), 90.0, 300, 250, 300, 250, unit.limit, 28, 1000, 0))


def temporary(watts):
    return RulesConfig(automation_enabled=True, default_watts=300, schedule=[], dynamic=Dynamic(enabled=False),
                       temporary=Temporary(watts, time.time() + 3600))


def test_temporary_rule_on_one_device_is_not_fought_by_the_other():
    unit = Unit(300)
    here, there = device(unit, "here"), device(unit, "there")
    read(here, unit), read(there, unit)
    here.set_rules(temporary(1400), persist=False)
    for _ in range(20):                          # the other one has not heard of the rule yet
        read(here, unit), read(there, unit)
    assert unit.log == [("here", 1400)] and unit.limit == 1400 and there.asked == 1
    there.set_rules(temporary(1400), persist=False, local=False)        # the sync brings it
    read(there, unit), read(here, unit)
    assert unit.log == [("here", 1400)] and not here.guard_tripped


def test_override_happens_once_the_others_have_nothing_new():
    unit = Unit(300)
    eng = device(unit, "here")
    read(eng, unit)
    unit.limit = 1800                            # changed in the EcoFlow app
    read(eng, unit)
    assert unit.log == [] and eng.asked == 1
    eng.peers_checked()
    assert unit.log == [("here", 300)]


def test_own_rule_change_is_sent_at_once():
    unit = Unit(300)
    eng = device(unit, "here")
    read(eng, unit)
    eng.rules.default_watts = 900               # e.g. a schedule window starting
    eng.evaluate()
    assert unit.log == [("here", 900)] and eng.asked == 0


def test_without_sync_the_rules_apply_immediately():
    unit = Unit(1800)
    eng = device(unit, "here", can_ask=False)
    read(eng, unit)
    assert unit.log == [("here", 300)]


def test_the_wait_is_bounded(monkeypatch):
    monkeypatch.setattr(engine_mod, "HOLD_MAX", 0)
    unit = Unit(1800)
    eng = device(unit, "here")
    read(eng, unit)
    assert unit.log == [("here", 300)]
