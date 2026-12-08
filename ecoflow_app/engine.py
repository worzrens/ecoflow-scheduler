"""Applies the rules: compares the desired limit with the device's and sends changes."""
from __future__ import annotations

import time
from collections import deque
from datetime import datetime

from PySide6.QtCore import QObject, QTimer, Signal

from .api import EcoflowClient, Telemetry
from .rules import RulesConfig, describe_rules, effective_watts
from .settings import save_rules

RESEND_AFTER = 90  # seconds before re-sending the same command
GUARD_MAX_SENDS = 4    # more than this many commands ...
GUARD_WINDOW = 600     # ... within this many seconds => another controller is probably fighting us
HOLD_MAX = 60          # longest wait for news from the other devices before overriding somebody else's limit
SLEEP_GAP = 600        # readings resume after this long: what we last saw says nothing any more


class RuleEngine(QObject):
    changed = Signal(int, str)   # effective watts, reason
    guard = Signal(str)          # conflict guard tripped (automation paused until rules are saved again)
    saved = Signal()             # the user changed the rules on this device (not: received from another one)

    def __init__(self, client: EcoflowClient | None, rules: RulesConfig):
        super().__init__()
        self.client = client
        self.rules = rules
        self.last: Telemetry | None = None
        self._below = 0
        self._sent: tuple[int, float] | None = None
        self._sends: deque[float] = deque()
        self.guard_tripped = False
        # set by the controller: starts a look at the other devices' settings, False if there is no way to
        self.ask_others = None
        self._seen: int | None = None            # the unit's limit at the previous look
        self._mine: deque[tuple[int, float]] = deque(maxlen=8)      # limits we sent, and when
        self._hold_until = 0.0
        self.effective = (rules.default_watts, "Default")
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.evaluate)
        self._timer.start(15_000)

    def set_rules(self, rules: RulesConfig, persist: bool = True, local: bool = True):
        self.rules = rules
        if persist:
            save_rules(rules)
        self._sent = None
        self._sends.clear()
        self.guard_tripped = False  # the user acted: resume
        self._hold_until = 0.0      # and the new rules apply at once
        self._seen = self.last.cfg_limit if self.last else None
        if local and persist:
            self.saved.emit()
        self.evaluate()

    def describe(self):
        return describe_rules(self.rules, datetime.now(), self.last.soc if self.last else None, self._below,
                              self.last.cfg_limit if self.last else None)

    def peers_checked(self):
        """The look at the other devices is over (whatever it found): apply our rules again."""
        self._hold_until = 0.0
        self.evaluate()

    def on_telemetry(self, t: Telemetry):
        if self.last and t.ts - self.last.ts > SLEEP_GAP:
            self._seen = None
        self.last = t
        self.evaluate()

    def evaluate(self):
        r = self.rules
        if r.temporary and time.time() >= r.temporary.until:
            r.temporary = None
            save_rules(r)
        soc = self.last.soc if self.last else None
        cur = self.last.cfg_limit if self.last else None
        w, reason, self._below = effective_watts(r, datetime.now(), soc, self._below, cur)
        if (w, reason) != self.effective:
            self.effective = (w, reason)
            self.changed.emit(w, reason)
        if not (r.automation_enabled and self.client and self.last):
            return
        now = time.time()
        moved, self._seen = cur != self._seen, cur
        if cur == w:
            self._sent, self._hold_until = None, 0.0
            return
        # Our rules changing is ours to send at once. The unit's limit changing by someone else's hand may be another
        # device's newer rule (a temporary one, say) that has not reached us yet: look before overriding it.
        ours = any(v == cur and now - at < RESEND_AFTER for v, at in self._mine)
        if moved and not ours and self.ask_others and self.ask_others():
            self._hold_until = now + HOLD_MAX
        if now < self._hold_until:
            return
        if self._sent and self._sent[0] == w and time.time() - self._sent[1] < RESEND_AFTER:
            return
        if self.guard_tripped:
            return
        while self._sends and now - self._sends[0] > GUARD_WINDOW:
            self._sends.popleft()
        if len(self._sends) >= GUARD_MAX_SENDS:
            self.guard_tripped = True
            self.guard.emit(f"Sent {len(self._sends)} commands in {GUARD_WINDOW // 60} min - another controller "
                            "(second PC or the phone app) may be changing the limit. Automation paused; "
                            "press Save & apply to resume.")
            return
        if self.client.set_ac_limit(w):
            self._sent = (w, now)
            self._sends.append(now)
            self._mine.append((w, now))
