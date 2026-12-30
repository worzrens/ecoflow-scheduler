"""Power-outage views: what really happened, and what the distribution company's schedule said would happen.

7 days   -> one full-height 24 h box per day (columns).
1-3 days -> calendar layout: hour grid, wide day columns, event-like blocks with text.
Real chart:     green = grid power, blank = outage, grey = no data (estimates are merged into the zones).
Violet dashed outline = emergency outage reported for the user's address (either chart).
Expected chart: green = power on, ORANGE DASHED OUTLINE without fill = planned outage, dotted = possible outage.
The real chart can overlay the planned outages (orange dashed outlines) to compare how the day really went.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QMenu, QVBoxLayout, QWidget

from .analytics import fmt_energy
from .charts import CARD, CARD2, GREEN, GRID, MUTED, ORANGE, TEXT
from .controller import Controller
from .power import (MAX_GAP, Segment, apply_marks, fill_gaps, grid_segments, join_blips, link_battery, merge_same_kind,
                    outage_count, outage_seconds, resolve_marks, slice_segments)
from .schedule import count_of, seconds_of

BLANK = CARD                # "no electricity" is drawn as the empty card colour
NODATA = "#2c3038"
OUTAGE_TEXT = "#f87171"
VIOLET = "#c084fc"
OFF_KINDS = ("outage", "maybe", "emergency")          # schedule kinds that get an outline
RANGES = {"Today": 1, "3 days": 3, "7 days": 7}
EXPECTED_RANGES = {"Today": (0, 1), "Today + tomorrow": (0, 2), "3 days": (2, 3), "7 days": (6, 7)}   # (days back, days shown)


def fmt_hm(seconds: float) -> str:
    m = int(round(seconds / 60))
    if m <= 0:
        return "0m"
    h, mi = divmod(m, 60)
    return f"{h}h {mi:02d}m" if h else f"{mi}m"


def hhmm(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")


@dataclass
class DayInfo:
    start: float                 # local midnight
    end: float                   # next midnight
    segments: list[Segment]


KIND_TEXT = {"grid": ("Electricity", GREEN), "outage": ("No electricity", OUTAGE_TEXT), "nodata": ("No data", MUTED)}
PLAN_TEXT = {"grid": ("Power on", GREEN), "outage": ("Planned outage", ORANGE), "maybe": ("Possible outage", ORANGE),
             "emergency": ("Emergency outage", VIOLET), "nodata": ("No schedule", MUTED)}


def _outline(kind: str, alpha: int = 255) -> QPen | None:
    """Dashed outline for a planned (orange) or emergency (violet) outage, dotted for a possible one."""
    c = QColor(VIOLET if kind == "emergency" else ORANGE)
    if kind in ("outage", "emergency"):
        pen = QPen(c, 1.8)
        pen.setDashPattern([4.0, 3.0])
        return pen
    if kind == "maybe":
        c.setAlpha(150 if alpha == 255 else alpha)
        pen = QPen(c, 1.5)
        pen.setDashPattern([1.2, 3.0])
        return pen
    return None


def _energy_known(s: Segment) -> bool:
    return not (s.manual_spans and s.out_kwh <= 0)      # marked by hand with nothing nearby to estimate from


def markable_zone(gaps: list[tuple[float, float]], seg: Segment, t: float) -> tuple[float, float] | None:
    """The stretch without data meant by a click on `seg` at time `t`: the one under the pointer, else the longest one
    inside the block (an estimated part can be only a few pixels high)."""
    under = next((g for g in gaps if g[0] <= t <= g[1]), None)
    if under:
        return under
    inside = [g for g in gaps if min(g[1], seg.end) - max(g[0], seg.start) > 1]
    return max(inside, key=lambda g: g[1] - g[0], default=None)


class OutageTimeline(QWidget):
    mark_requested = Signal(float, float, str)      # start, end, 'grid' | 'outage' | 'clear'

    def __init__(self, mode: str = "real"):
        super().__init__()
        self.mode = mode                                    # "real" | "plan"
        self.days: list[DayInfo] = []
        self.overlay: list[DayInfo] | None = None           # planned outages drawn over the real ones
        self.now = time.time()
        self.calendar = False
        self.gaps: list[tuple[float, float]] = []           # stretches without any recorded data (can be marked)
        self._hover: tuple[int, Segment | None, QPointF, Segment | None] | None = None
        self.setMouseTracking(True)
        self.setMinimumHeight(330)

    def set_data(self, days: list[DayInfo], now: float, overlay: list[DayInfo] | None = None):
        self.days, self.now, self.overlay = days, now, overlay
        self.calendar = len(days) <= 3
        self.setMinimumHeight(620 if self.calendar else 330)
        self.update()

    # ------------------------------------------------------------ helpers
    @property
    def _texts(self):
        return PLAN_TEXT if self.mode == "plan" else KIND_TEXT

    def _title(self, s: Segment) -> str:
        return s.note or self._texts[s.kind][0]

    @staticmethod
    def _range(s: Segment, d: DayInfo) -> str:
        end = "24:00" if s.end >= d.end - 1 else hhmm(s.end)
        return f"{hhmm(s.start)}–{end}"

    def _geom(self):
        if self.calendar:
            r = QRectF(58, 70, max(10, self.width() - 58 - 10), max(10, self.height() - 70 - 10))
        else:
            r = QRectF(58, 12, max(10, self.width() - 58 - 12), max(10, self.height() - 12 - 44))
        return r, r.width() / max(1, len(self.days))

    def _col(self, i: int, r: QRectF, slot: float) -> QRectF:
        if self.calendar:
            return QRectF(r.left() + slot * i + 5, r.top(), slot - 10, r.height())
        w = min(58.0, slot * 0.62)
        cx = r.left() + slot * (i + 0.5)
        return QRectF(cx - w / 2, r.top(), w, r.height())

    def _fill_segment(self, p: QPainter, rect: QRectF, s: Segment):
        color = {"grid": GREEN, "outage": BLANK, "maybe": GREEN, "emergency": BLANK, "nodata": NODATA}[s.kind]
        p.fillRect(rect, QColor(color))

    def _seg_rect(self, d: DayInfo, col: QRectF, s: Segment, inset: float = 0.0) -> QRectF:
        span = d.end - d.start
        y0 = col.top() + (s.start - d.start) / span * col.height()
        y1 = col.top() + (s.end - d.start) / span * col.height()
        return QRectF(col.left() + inset, y0 + inset, col.width() - 2 * inset, max(2.0, y1 - y0 - 2 * inset))

    def _draw_outline(self, p: QPainter, rect: QRectF, pen: QPen, radius: float = 6):
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect, min(radius, rect.height() / 2), min(radius, rect.height() / 2))

    def _draw_overlay(self, p: QPainter, i: int, col: QRectF):
        """Scheduled outages as orange dashed outlines on top of what really happened."""
        if not self.overlay or i >= len(self.overlay):
            return
        d = self.overlay[i]
        for s in d.segments:
            pen = _outline(s.kind)
            if pen is not None:
                self._draw_outline(p, self._seg_rect(d, col, s, 2.0), pen)

    def _highlight_planned(self, p: QPainter, i: int, d: DayInfo, col: QRectF):
        """Solid outline around the planned block under the mouse where nothing real exists yet (the future)."""
        if not self._hover or self._hover[1] is not None or self._hover[0] != i:
            return
        s = self._hover[3]
        self._draw_outline(p, self._seg_rect(d, col, s, 2.0), QPen(QColor(PLAN_TEXT[s.kind][1]), 2.0))

    # ------------------------------------------------------------ painting
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        (self._paint_calendar if self.calendar else self._paint_columns)(p)
        self._paint_bubble(p)

    def _paint_columns(self, p: QPainter):
        r, slot = self._geom()
        small = QFont(self.font())
        small.setPointSize(8)
        p.setFont(small)
        for label, frac in (("00:00", 0), ("06:00", .25), ("12:00", .5), ("18:00", .75), ("23:59", 1)):
            y = r.top() + frac * r.height()
            p.setPen(QPen(QColor(GRID), 1, Qt.DashLine))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(0, y - 9, r.left() - 8, 18), Qt.AlignRight | Qt.AlignVCenter, label)
        hov_i = self._hover[0] if self._hover else -1
        hov_seg = self._hover[1] if self._hover else None
        for i, d in enumerate(self.days):
            col = self._col(i, r, slot)
            path = QPainterPath()
            path.addRoundedRect(col, 8, 8)
            p.save()
            p.setClipPath(path)
            for s in d.segments:
                self._fill_segment(p, self._seg_rect(d, col, s), s)
            if hov_seg is not None and i == hov_i:
                p.fillRect(self._seg_rect(d, col, hov_seg), QColor(255, 255, 255, 38))
            p.restore()
            if self.mode == "plan":                              # planned outages: orange dashed outline, no fill
                for s in d.segments:
                    pen = _outline(s.kind)
                    if pen is not None:
                        self._draw_outline(p, self._seg_rect(d, col, s, 1.5), pen, 5)
            self._draw_overlay(p, i, col)
            self._highlight_planned(p, i, d, col)
            p.setPen(QPen(QColor("#4a505c" if i == hov_i else "#2f343d"), 1.2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(col, 8, 8)
            dt = datetime.fromtimestamp(d.start)
            f = QFont(self.font())
            f.setPointSize(9)
            f.setBold(i == hov_i)
            p.setFont(f)
            p.setPen(QColor(TEXT if i == hov_i else MUTED))
            p.drawText(QRectF(col.center().x() - slot / 2, r.bottom() + 8, slot, 16), Qt.AlignCenter, dt.strftime("%a"))
            p.setFont(small)
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(col.center().x() - slot / 2, r.bottom() + 24, slot, 14), Qt.AlignCenter, dt.strftime("%d.%m"))

    def _paint_calendar(self, p: QPainter):
        r, slot = self._geom()
        hour_h = r.height() / 24
        step = 1 if hour_h >= 26 else (2 if hour_h >= 15 else 3)
        small = QFont(self.font())
        small.setPointSize(8)
        p.setFont(small)
        for h in range(0, 25):
            y = r.top() + h * hour_h
            p.setPen(QPen(QColor("#262a31"), 1))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            if h < 24 and h % step == 0:
                p.setPen(QColor(MUTED))
                p.drawText(QRectF(0, y - 8, r.left() - 8, 16), Qt.AlignRight | Qt.AlignVCenter, f"{h:02d}:00")
        for i in range(len(self.days) + 1):
            x = r.left() + slot * i
            p.setPen(QPen(QColor("#262a31"), 1))
            p.drawLine(QPointF(x, r.top() - 8), QPointF(x, r.bottom()))
        hov_i = self._hover[0] if self._hover else -1
        hov_seg = self._hover[1] if self._hover else None
        today = datetime.now().date()
        for i, d in enumerate(self.days):
            col = self._col(i, r, slot)
            dt = datetime.fromtimestamp(d.start)
            p.setFont(small)
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(col.left(), 4, col.width(), 16), Qt.AlignCenter, dt.strftime("%a").upper())
            big = QFont(self.font())
            big.setPointSize(15)
            circle = QRectF(col.center().x() - 20, 22, 40, 40)
            if dt.date() == today:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(GREEN))
                p.drawEllipse(circle)
            p.setFont(big)
            p.setPen(QColor("#06130c" if dt.date() == today else TEXT))
            p.drawText(circle, Qt.AlignCenter, str(dt.day))
            for s in d.segments:
                rect = self._seg_rect(d, col, s, 0.0)
                rect.adjust(0, 1, 0, -1)
                path = QPainterPath()
                path.addRoundedRect(rect, min(8, rect.height() / 2), min(8, rect.height() / 2))
                p.save()
                p.setClipPath(path)
                self._fill_segment(p, rect, s)
                p.restore()
                pen = None
                if self.mode == "plan":
                    pen = _outline(s.kind)
                elif s.kind == "outage":                       # real outage: blank block with a quiet dashed border
                    pen = QPen(QColor("#5a606c"), 1.2)
                    pen.setDashPattern([3.0, 3.0])
                if pen is not None:
                    self._draw_outline(p, rect.adjusted(0.8, 0.8, -0.8, -0.8), pen, 8)
                if hov_seg is s and i == hov_i:
                    p.setPen(QPen(QColor("#ffffff"), 1.6))
                    p.setBrush(Qt.NoBrush)
                    p.drawPath(path)
            self._draw_overlay(p, i, col)
            for s in d.segments:                              # last, so a planned outline never runs through text
                rect = self._seg_rect(d, col, s, 0.0).adjusted(0, 1, 0, -1)
                self._block_text(p, rect, s, d, self._back(s) if self.overlay else None)
            self._highlight_planned(p, i, d, col)
            if d.start <= self.now < d.end:   # "now" line like a calendar
                span = d.end - d.start
                y = col.top() + (self.now - d.start) / span * col.height()
                p.setPen(QPen(QColor("#ef4444"), 1.6))
                p.drawLine(QPointF(col.left() - 4, y), QPointF(col.right(), y))
                p.setBrush(QColor("#ef4444"))
                p.setPen(Qt.NoPen)
                p.drawEllipse(QPointF(col.left() - 4, y), 4, 4)

    def _back(self, s: Segment) -> str:
        """The colour a block of the real chart is filled with."""
        return {"grid": GREEN, "outage": BLANK, "maybe": GREEN, "nodata": NODATA}[s.kind]

    def _text_line(self, p: QPainter, area: QRectF, text: str, block: QRectF, back: str | None):
        """One line of block text, on a patch of the block's colour that interrupts whatever runs behind it."""
        if back:
            width = p.fontMetrics().horizontalAdvance(text)
            patch = QRectF(area.left() - 4, area.top(), width + 8, area.height()) & block.adjusted(2, 2, -2, -2)
            p.fillRect(patch, QColor(back))
        p.drawText(area, Qt.AlignLeft | Qt.AlignVCenter, text)

    def _block_text(self, p: QPainter, rect: QRectF, s: Segment, d: DayInfo, back: str | None = None):
        if rect.height() < 18 or rect.width() < 70:
            return
        f = QFont(self.font())
        f.setPointSize(9)
        f.setBold(True)
        p.setFont(f)
        color = self._texts[s.kind][1]
        p.setPen(QColor("#06260f" if s.kind in ("grid", "maybe") and (self.mode == "real" or s.kind == "grid") else
                        (color if s.kind != "nodata" else MUTED)))
        when = self._range(s, d)
        extra = ""
        if self.mode == "real" and s.kind != "nodata":
            if _energy_known(s):
                extra = f" · {'~' if s.guessed else ''}{fmt_energy(s.out_kwh)}"
            if s.battery(True):
                extra += f" · {s.battery(True)}"
        inner = rect.adjusted(9, 4, -6, -2)
        if rect.height() >= 42:
            self._text_line(p, QRectF(inner.left(), inner.top(), inner.width(), 16), self._title(s), rect, back)
            f.setBold(False)
            f.setPointSize(8)
            p.setFont(f)
            self._text_line(p, QRectF(inner.left(), inner.top() + 16, inner.width(), 16), when + extra, rect, back)
        else:
            f.setPointSize(8)
            p.setFont(f)
            self._text_line(p, QRectF(inner.left(), inner.top(), inner.width(), 16), f"{self._title(s)}  {when}",
                            rect, back)

    def _planned_lines(self, s: Segment, d: DayInfo) -> list[tuple[str, str]]:
        lines = [(s.note or PLAN_TEXT[s.kind][0], PLAN_TEXT[s.kind][1]), (self._range(s, d), TEXT), (fmt_hm(s.seconds), MUTED)]
        if s.start > self.now:
            lines.append((f"Starts in {fmt_hm(s.start - self.now)}", MUTED))
        elif s.end > self.now:
            lines.append((f"Ends in {fmt_hm(s.end - self.now)} ({'estimate' if s.kind == 'emergency' else 'if on schedule'})", MUTED))
        return lines

    def _paint_bubble(self, p: QPainter):
        if not self._hover:
            return
        hi, s, pos, sched = self._hover
        d = self.days[hi]
        if s is None:
            self._draw_bubble(p, pos, self._planned_lines(sched, d))
            return
        name, color = self._texts[s.kind]
        lines = [(s.note or name, color), (self._range(s, d), TEXT)]
        if self.mode == "real" and s.est_seconds > 1:
            lines.append((f"{fmt_hm(s.seconds)} total / {fmt_hm(s.est_seconds)} estimated", TEXT))
        else:
            lines.append((fmt_hm(s.seconds), MUTED))
        if self.mode == "real":
            if s.manual_seconds > 1:
                lines.append((f"{fmt_hm(s.manual_seconds)} marked by hand", TEXT))
            if s.kind != "nodata":
                if _energy_known(s):
                    lines.append((f"Power used: {'~' if s.guessed else ''}{fmt_energy(s.out_kwh)}", MUTED))
                if s.battery():
                    lines.append((s.battery(), MUTED))
                if s.gap_from is not None:
                    lines.append((f"Was {round(s.gap_from)}% before; recharged while not recorded", MUTED))
            else:
                lines.append(("Nothing was recorded (app off or unit offline)", MUTED))
            if self._zone(s, self._time_at(hi, pos)):
                lines.append(("Click to mark: electricity or outage", GREEN))
        elif s.detail:
            lines.append((s.detail, MUTED))
        if sched is not None and sched.kind == "emergency":
            lines.append((f"Reported: {(sched.note or 'emergency outage').lower()} {self._range(sched, d)}", VIOLET))
        elif sched is not None and sched.kind in OFF_KINDS:
            lines.append((f"Schedule: {PLAN_TEXT[sched.kind][0].lower()} {hhmm(sched.start)}–{hhmm(sched.end)}", ORANGE))
        elif self.overlay is not None and self.mode == "real" and s.kind == "outage":
            lines.append(("Schedule: no outage planned", MUTED))
        self._draw_bubble(p, pos, lines)

    def _draw_bubble(self, p: QPainter, pos: QPointF, lines: list[tuple[str, str]]):
        f = QFont(self.font())
        f.setPointSize(9)
        f.setBold(True)
        p.setFont(f)
        fm = p.fontMetrics()
        w = max(fm.horizontalAdvance(t) for t, _ in lines) + 26
        h = len(lines) * 19 + 14
        bx = pos.x() + 16 if pos.x() + 16 + w < self.width() else pos.x() - 16 - w
        by = max(2, min(pos.y() - h / 2, self.height() - h - 2))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(CARD2))
        p.drawRoundedRect(QRectF(bx, by, w, h), 12, 12)
        for k, (txt, col) in enumerate(lines):
            p.setPen(QColor(col))
            p.drawText(QRectF(bx + 13, by + 7 + k * 19, w - 16, 19), Qt.AlignLeft | Qt.AlignVCenter, txt)

    # ------------------------------------------------------------ interaction
    def _time_at(self, i: int, pos: QPointF) -> float:
        r, _ = self._geom()
        d = self.days[i]
        return d.start + (pos.y() - r.top()) / r.height() * (d.end - d.start)

    def _zone(self, s: Segment | None, t: float) -> tuple[float, float] | None:
        return markable_zone(self.gaps, s, t) if self.mode == "real" and s is not None else None

    def mousePressEvent(self, e):
        self.mouseMoveEvent(e)
        if not self._hover or e.button() not in (Qt.LeftButton, Qt.RightButton):
            return
        i, seg, pos, _ = self._hover
        zone = self._zone(seg, self._time_at(i, pos))
        if zone is None:
            return
        a, b = zone
        menu = QMenu(self)
        fmt = "%H:%M" if datetime.fromtimestamp(a).date() == datetime.fromtimestamp(b).date() else "%d.%m %H:%M"
        title = menu.addAction(f"No data {datetime.fromtimestamp(a).strftime(fmt)}–"
                               f"{datetime.fromtimestamp(b).strftime(fmt)}  ({fmt_hm(b - a)})")
        title.setEnabled(False)
        menu.addSeparator()
        menu.addAction("There was electricity").setData("grid")
        menu.addAction("There was no electricity (outage)").setData("outage")
        if any(min(s.end, b) - max(s.start, a) > 1 and s.manual_spans for d in self.days for s in d.segments):
            menu.addAction("Remove mark (back to estimate)").setData("clear")
        chosen = menu.exec(e.globalPosition().toPoint())
        if chosen is not None and chosen.data():
            self.mark_requested.emit(a, b, chosen.data())

    def mouseMoveEvent(self, e):
        r, slot = self._geom()
        pos = e.position()
        i = int((pos.x() - r.left()) // slot) if slot else -1
        seg = sched = None
        if 0 <= i < len(self.days) and r.top() <= pos.y() <= r.bottom():
            col = self._col(i, r, slot)
            if col.left() - 4 <= pos.x() <= col.right() + 4:
                d = self.days[i]
                t = d.start + (pos.y() - r.top()) / r.height() * (d.end - d.start)
                seg = next((s for s in d.segments if s.start <= t <= s.end), None)
                if self.overlay and i < len(self.overlay):
                    sched = next((s for s in self.overlay[i].segments if s.start <= t <= s.end), None)
        planned_only = seg is None and sched is not None and sched.kind in OFF_KINDS   # still in the future
        self._hover = (i, seg, pos, sched) if seg is not None or planned_only else None
        clickable = seg is not None and self._zone(seg, self._time_at(i, pos)) is not None
        self.setCursor(Qt.PointingHandCursor if clickable else Qt.ArrowCursor)
        self.update()

    def leaveEvent(self, _):
        self._hover = None
        self.update()


# ====================================================================== cards
def _header(card: QFrame, caption: str):
    """Common card header: caption, big value + sub text on the left, controls on the right. Returns the widgets."""
    lay = QVBoxLayout(card)
    lay.setContentsMargins(20, 16, 20, 16)
    lay.setSpacing(8)
    head = QHBoxLayout()
    left = QVBoxLayout()
    lbl_caption = QLabel(caption)
    lbl_caption.setObjectName("muted")
    vrow = QHBoxLayout()
    lbl_value = QLabel("--")
    lbl_value.setObjectName("bigvalue")
    lbl_sub = QLabel("")
    lbl_sub.setObjectName("muted")
    vrow.addWidget(lbl_value)
    vrow.addWidget(lbl_sub)
    vrow.addStretch()
    left.addWidget(lbl_caption)
    left.addLayout(vrow)
    head.addLayout(left, 1)
    return lay, head, lbl_caption, lbl_value, lbl_sub


def _day_infos(first: datetime, n: int, segs: list[Segment]) -> list[DayInfo]:
    out = []
    for k in range(n):
        d0 = first + timedelta(days=k)
        t0, t1 = d0.timestamp(), (d0 + timedelta(days=1)).timestamp()
        out.append(DayInfo(t0, t1, slice_segments(segs, t0, t1)))
    return out


class OutageCard(QFrame):
    """What really happened. Optionally overlays the planned outages (orange dashed outlines) for comparison."""

    def __init__(self, ctrl: Controller):
        super().__init__()
        self.setObjectName("card")
        self.ctrl = ctrl
        lay, head, self.lbl_caption, self.lbl_value, self.lbl_sub = _header(self, "Time without electricity")
        self.cb_overlay = QCheckBox("Compare with schedule")
        self.cb_overlay.setToolTip("Draw the planned outages (orange dashed outlines) over the real ones")
        self.cb_overlay.toggled.connect(lambda *_: self.refresh())
        self.cmb = QComboBox()
        self.cmb.setObjectName("pill")
        self.cmb.addItems(list(RANGES))
        self.cmb.setCurrentText("3 days")
        self.cmb.currentTextChanged.connect(lambda *_: self.refresh())
        controls = QHBoxLayout()                    # checkbox + range share one row and one centre line
        controls.setSpacing(14)
        controls.addWidget(self.cb_overlay, 0, Qt.AlignVCenter)
        controls.addWidget(self.cmb, 0, Qt.AlignVCenter)
        head.addLayout(controls, 0)
        lay.addLayout(head)
        self.legend = QLabel("")
        self.legend.setObjectName("muted")
        lay.addWidget(self.legend)
        self.chart = OutageTimeline("real")
        self.chart.mark_requested.connect(ctrl.add_mark)      # history_changed then redraws the statistics
        lay.addWidget(self.chart, 1)

    def _legend(self, overlay: bool) -> str:
        s = (f'<span style="color:{GREEN}">&#9632;</span> Electricity &nbsp;&nbsp; '
             f'<span style="color:#8b93a1">&#9633; No electricity</span> &nbsp;&nbsp; '
             f'<span style="color:{NODATA}">&#9632;</span> No data')
        if overlay:
            s += f' &nbsp;&nbsp; <span style="color:{ORANGE}">&#9633; Planned outage (schedule)</span>'
            s += f' &nbsp;&nbsp; <span style="color:{VIOLET}">&#9633; Emergency outage</span>'
        return s

    def refresh(self):
        now = time.time()
        ndays = RANGES[self.cmb.currentText()]
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        first = today - timedelta(days=ndays - 1)
        end = today + timedelta(days=1)
        # always estimate over the longest range, so a gap that starts before the first shown day still has a
        # neighbour to be estimated from (and every range shows the same thing for the same day)
        context = today - timedelta(days=max(RANGES.values()) - 1)
        rows = self.ctrl.history.range(context.timestamp() - 300)
        # whole range at once so estimates can use data on either side (also across midnight)
        raw = grid_segments(rows, context.timestamp(), end.timestamp(), now)
        self.chart.gaps = [(s.start, s.end) for s in raw if s.kind == "nodata"]
        marked = apply_marks(raw, resolve_marks(self.ctrl.history.marks()))
        estimated = link_battery(join_blips(merge_same_kind(fill_gaps(marked))))
        whole = slice_segments(estimated, first.timestamp(), end.timestamp())
        days = _day_infos(first, ndays, whole)
        configured = self.ctrl.schedule_configured
        self.cb_overlay.setEnabled(configured)
        if not configured:
            self.cb_overlay.setToolTip("Choose your region and group in Settings > Outage schedule first")
        overlay = None
        planned = None
        if self.cb_overlay.isChecked() and configured:
            exp = self.ctrl.expected_segments(first.timestamp(), end.timestamp())
            overlay = _day_infos(first, ndays, exp)
            planned = seconds_of(self.ctrl.expected_segments(first.timestamp(), end.timestamp(), False), "outage")
        self.chart.set_data(days, now, overlay)
        self.legend.setText(self._legend(overlay is not None))
        total = outage_seconds(whole)
        est = outage_seconds(whole, only_guessed=True)
        count = outage_count(whole)
        self.lbl_caption.setText(f"Time without electricity - {self.cmb.currentText()}")
        self.lbl_value.setText(("~" if est > 0 else "") + fmt_hm(total) if total > 0 else "None")
        sub = f"{count} outage{'s' if count != 1 else ''}" if count else "no outages recorded"
        if est > 0:
            sub += f" · {fmt_hm(est)} estimated"
        manual = sum(s.manual_seconds for s in whole if s.kind == "outage")
        if manual > 0:
            sub += f" · {fmt_hm(manual)} marked by hand"
        if planned is not None:
            sub += f" · schedule said {fmt_hm(planned)}"
        self.lbl_sub.setText(sub)


class ExpectedOutageCard(QFrame):
    """What the schedule says: planned outages for the chosen region and group (orange dashed outlines, no fill)."""

    def __init__(self, ctrl: Controller):
        super().__init__()
        self.setObjectName("card")
        self.ctrl = ctrl
        lay, head, self.lbl_caption, self.lbl_value, self.lbl_sub = _header(self, "Expected outages (schedule)")
        self.cmb = QComboBox()
        self.cmb.setObjectName("pill")
        self.cmb.addItems(list(EXPECTED_RANGES))
        self.cmb.setCurrentText("3 days")
        self.cmb.currentTextChanged.connect(lambda *_: self.refresh())
        head.addWidget(self.cmb, 0)
        lay.addLayout(head)
        self.legend = QLabel(
            f'<span style="color:{GREEN}">&#9632;</span> Power on &nbsp;&nbsp; '
            f'<span style="color:{ORANGE}">&#9633; Planned outage</span> &nbsp;&nbsp; '
            f'<span style="color:{ORANGE}">&#9676; Possible outage</span> &nbsp;&nbsp; '
            f'<span style="color:{VIOLET}">&#9633; Emergency outage</span> &nbsp;&nbsp; '
            f'<span style="color:{NODATA}">&#9632;</span> No schedule (not fetched / not published / not saved)')
        self.legend.setObjectName("muted")
        lay.addWidget(self.legend)
        self.hint = QLabel("Choose your region and queue (group) in Settings > Outage schedule.")
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        self.chart = OutageTimeline("plan")
        lay.addWidget(self.chart, 1)

    def refresh(self):
        c = self.ctrl
        configured = c.schedule_configured
        self.hint.setVisible(not configured)
        self.chart.setVisible(configured)
        self.legend.setVisible(configured)
        if not configured:
            self.lbl_value.setText("--")
            self.lbl_sub.setText("not configured")
            return
        back, total_days = EXPECTED_RANGES[self.cmb.currentText()]
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        first = today - timedelta(days=back)
        end = first + timedelta(days=total_days)
        segs = c.expected_segments(first.timestamp(), end.timestamp())
        days = _day_infos(first, total_days, segs)
        for d in days:           # not fetched yet / fetch failed / not published yet / not saved while the app was off
            for s in d.segments:
                if s.kind == "nodata":
                    s.note, s.detail = c.schedule_note(d.start, today.timestamp())
        self.chart.set_data(days, time.time())
        plan = c.expected_segments(first.timestamp(), end.timestamp(), False)
        planned, maybe, count = seconds_of(plan, "outage"), seconds_of(plan, "maybe"), count_of(plan, "outage")
        emergency = seconds_of(segs, "emergency")
        saved = seconds_of(plan, "nodata") < (end - first).total_seconds()
        self.lbl_caption.setText(f"Expected without electricity - {self.cmb.currentText()} · group {c.settings.outage_group}")
        self.lbl_value.setText(fmt_hm(planned) if planned > 0 else "None")
        if not saved:
            note = next((s.note for d in days for s in d.segments if s.kind == "nodata" and s.note), "no schedule")
            self.lbl_sub.setText(note.lower() + (f" · {fmt_hm(emergency)} emergency" if emergency > 0 else ""))
            return
        sub = f"{count} planned outage{'s' if count != 1 else ''}" if count else "no outages planned"
        if maybe > 0:
            sub += f" · +{fmt_hm(maybe)} possible"
        if emergency > 0:
            sub += f" · {fmt_hm(emergency)} emergency"
        missing = sorted({s.note for d in days for s in d.segments if s.kind == "nodata" and s.note})
        if missing:
            sub += f" · " + ", ".join(m.lower() for m in missing)        # e.g. "not published yet"
        self.lbl_sub.setText(sub)
