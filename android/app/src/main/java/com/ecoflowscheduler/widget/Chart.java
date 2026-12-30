package com.ecoflowscheduler.widget;

import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.DashPathEffect;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.graphics.Typeface;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.Date;
import java.util.List;
import java.util.Locale;

/**
 * The widget's graphs. draw(): one row per day - the thick bar is what really happened
 * (green = electricity, red = none, grey = no data), the thin bar under it the planned schedule. drawDay(): one day
 * (or today and tomorrow in one piece) top to bottom, with the planned (orange) and emergency (violet) outages as
 * dashed outlines over what really happened.
 */
final class Chart {
    private static final int GREEN = Color.rgb(0x2e, 0xe6, 0x8a), RED = Color.rgb(0xe5, 0x53, 0x4b),
            ORANGE = Color.rgb(0xf5, 0x9e, 0x0b), EMPTY = Color.rgb(0x2a, 0x2e, 0x36),
            TEXT = Color.rgb(0xe8, 0xea, 0xed), MUTED = Color.rgb(0x8b, 0x93, 0xa1);

    static final int VIOLET = Color.rgb(0xc0, 0x84, 0xfc);

    static final class Day {
        long start, end;
        long next;                 // the midnight inside, when tomorrow is attached (see withNext); else 0
        boolean nextUnknown;       // tomorrow is attached but its schedule is not published
        /** planned = the schedule; expected = the same with the emergency outages over it (this is drawn) */
        List<Segments.Seg> real = new ArrayList<>(), planned = new ArrayList<>(), expected = new ArrayList<>();
    }

    static final class Model {
        final List<Day> days = new ArrayList<>();
        double realOutage, plannedOutage, estimated;
        boolean hasSchedule;
        Day tomorrow;              // always there, also without a schedule
    }

    private Chart() {
    }

    static long midnight(long nowSec, int offsetDays) {
        Calendar c = Calendar.getInstance();
        c.setTimeInMillis(nowSec * 1000);
        c.set(Calendar.HOUR_OF_DAY, 0);
        c.set(Calendar.MINUTE, 0);
        c.set(Calendar.SECOND, 0);
        c.set(Calendar.MILLISECOND, 0);
        c.add(Calendar.DAY_OF_MONTH, offsetDays);
        return c.getTimeInMillis() / 1000;
    }

    /** The last `n` days including today, plus tomorrow when its schedule is already published. */
    static Model model(Repo.Data data, int n, long now) {
        Model m = new Model();
        // gaps are estimated from their neighbours, so always look at the same days as the app: otherwise a gap that
        // starts before the first shown day has nothing to be estimated from and shows as "no data" only here
        long context = midnight(now, 1 - Math.max(n, com.ecoflowscheduler.widget.Model.DAYS));   // not Chart.Model
        List<Segments.Seg> real = Segments.real(data.rows, data.marks, context, midnight(now, 1), now);
        for (int k = 0; k <= n; k++) {
            Day d = new Day();
            d.start = midnight(now, 1 - n + k);
            d.end = midnight(now, 2 - n + k);
            for (java.util.Map.Entry<Long, String> e : data.schedule.entrySet()) {
                if (e.getKey() + 43200 >= d.start && e.getKey() + 43200 < d.end) {
                    d.planned = Segments.scheduleDay(e.getKey(), e.getValue());
                }
            }
            d.expected = Segments.addEmergencies(d.planned, data.emergencies, d.start, d.end);
            boolean tomorrow = k == n;
            if (tomorrow) m.tomorrow = d;
            if (tomorrow && d.expected.isEmpty()) break;
            if (!tomorrow) {
                d.real = Segments.slice(real, d.start, d.end);
                m.realOutage += Segments.secondsOf(d.real, Segments.OUTAGE);
                m.plannedOutage += Segments.secondsOf(d.planned, Segments.OUTAGE);
                for (Segments.Seg s : d.real) {
                    if (s.kind != Segments.OUTAGE) continue;
                    for (double[] x : s.est) m.estimated += x[1] - x[0];
                }
            }
            m.hasSchedule |= !d.expected.isEmpty();
            m.days.add(d);
        }
        return m;
    }

    static String duration(double seconds) {
        long min = Math.round(seconds / 60);
        return min >= 60 ? String.format(Locale.ROOT, "%dh %02dm", min / 60, min % 60) : min + "m";
    }

    private static String clock(double ts) {
        return new SimpleDateFormat("HH:mm", Locale.ROOT).format(new Date((long) ts * 1000));
    }

    private static String clockEnd(double end, Day d) {
        return end >= d.end - 1 ? "24:00" : clock(end);
    }

    /** The day shown by the 1 day (today) and 3 day (today or up to two days back) views. */
    static Day selected(Model m, int days, int back) {
        int shown = days == 3 ? Math.max(0, Math.min(2, back)) : 0;
        return m.days.get(days - 1 - shown);
    }

    /** Today with tomorrow attached, as one stretch: blocks run on over midnight. */
    static Day withNext(Model m) {
        Day today = m.days.get(0), d = new Day();
        d.start = today.start;
        d.end = m.tomorrow.end;
        d.next = m.tomorrow.start;
        d.nextUnknown = m.tomorrow.planned.isEmpty();
        d.real = today.real;
        d.planned.addAll(today.planned);
        d.planned.addAll(m.tomorrow.planned);
        d.planned = Segments.merge(d.planned);
        d.expected.addAll(today.expected);
        d.expected.addAll(m.tomorrow.expected);
        d.expected = Segments.merge(d.expected);
        return d;
    }

    /** The emergency outage going on now, or null. */
    static Segments.Seg emergencyAt(Repo.Data data, long now) {
        Segments.Seg found = null;
        for (Segments.Seg s : data.emergencies) {
            if (s.start <= now && now < s.end) found = s;
        }
        return found;
    }

    /** "18:30", or "31.12 18:30" when that is not today. */
    static String clockOrDate(double ts, long today) {
        return ts < midnight(today, 1) ? clock(ts)
                : new SimpleDateFormat("d.MM HH:mm", Locale.ROOT).format(new Date((long) ts * 1000));
    }

    private static boolean off(int kind) {
        return kind == Segments.OUTAGE || kind == Segments.MAYBE || kind == Segments.EMERGENCY;
    }

    /** The day top to bottom in `slices` parts of `slicePx` pixels (see DayView). */
    static Bitmap drawDay(Day d, int width, int slicePx, int slices, float density, long now) {
        int height = slices * slicePx + Math.round(2 * DayView.PAD_DP * density);
        Bitmap bmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888);
        Canvas c = new Canvas(bmp);
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        Typeface bold = Typeface.create(Typeface.DEFAULT, Typeface.BOLD);
        float gutter = 32 * density, top = DayView.PAD_DP * density, h = slices * slicePx;
        float gx = gutter, gw = width - gutter;
        double span = d.end - d.start;

        p.setTextSize(9 * density);
        p.setTextAlign(Paint.Align.RIGHT);
        int hours = d.next > 0 ? 48 : 24;
        for (int hour = 0; hour <= hours; hour += 3) {
            float y = top + h * hour / hours;
            boolean nextDay = hour == 24 && hours == 48;          // midnight carries the new date instead of "00:00"
            p.setColor(nextDay ? MUTED : Color.rgb(0x26, 0x2a, 0x31));
            c.drawRect(nextDay ? 0 : gx, y, width, y + Math.max(1, density * 0.7f), p);
            if (nextDay) {
                p.setColor(TEXT);
                p.setTypeface(bold);
                p.setTextSize(8 * density);
                c.drawText(new SimpleDateFormat("EEE d", Locale.ENGLISH).format(new Date(d.next * 1000)),
                        gutter - 4 * density, y + 9 * density, p);
                p.setTypeface(Typeface.DEFAULT);
                p.setTextSize(9 * density);
                continue;
            }
            p.setColor(MUTED);
            c.drawText(String.format(Locale.ROOT, "%02d:00", hour > 24 && hour < 48 ? hour - 24 : Math.min(hour, 24)),
                    gutter - 4 * density, y + 3.2f * density, p);
        }
        if (d.nextUnknown) {
            p.setTextAlign(Paint.Align.LEFT);
            p.setColor(MUTED);
            float y = top + (float) ((d.next - d.start) / span) * h;
            c.drawText("No schedule for this day yet", gx + 10 * density, y + 15 * density, p);
        }

        // bottom to top: what happened, the planned outlines, then the text on patches of its block's colour (so a
        // dashed line never runs through it), then the "planned" tags where they cover no text
        p.setTextAlign(Paint.Align.LEFT);
        for (Segments.Seg s : d.real) {
            RectF b = block(d, s, gx, width, top, h, density);
            float radius = Math.min(6 * density, b.height() / 2);
            p.setStyle(Paint.Style.FILL);
            p.setColor(fill(s.kind));
            c.drawRoundRect(b, radius, radius, p);
            if (s.kind == Segments.OUTAGE) {
                p.setStyle(Paint.Style.STROKE);
                p.setStrokeWidth(1.2f * density);
                p.setColor(Color.rgb(0xb4, 0x49, 0x4f));
                c.drawRoundRect(b, radius, radius, p);
                p.setStyle(Paint.Style.FILL);
            }
        }

        for (Segments.Seg s : d.expected) {
            if (!off(s.kind)) continue;
            RectF q = planned(d, s, gx, width, top, h, density);
            p.setStyle(Paint.Style.STROKE);
            p.setStrokeWidth(1.7f * density);
            p.setColor(s.kind == Segments.EMERGENCY ? VIOLET : ORANGE);
            p.setPathEffect(new DashPathEffect(s.kind == Segments.MAYBE ? new float[]{2 * density, 4 * density}
                    : new float[]{6 * density, 4 * density}, 0));
            c.drawRoundRect(q, 7 * density, 7 * density, p);
            p.setPathEffect(null);
            p.setStyle(Paint.Style.FILL);
        }

        List<RectF> written = new ArrayList<>();            // where text is
        for (Segments.Seg s : d.real) {
            RectF b = block(d, s, gx, width, top, h, density);
            String name = s.kind == Segments.GRID ? "Electricity" : (s.kind == Segments.OUTAGE ? "No electricity" : "No data");
            int ink = s.kind == Segments.GRID ? Color.rgb(0x06, 0x26, 0x0f)
                    : (s.kind == Segments.OUTAGE ? Color.rgb(0xf8, 0x71, 0x71) : MUTED);
            String times = clock(s.start) + "–" + clockEnd(s.end, d);
            c.save();
            c.clipRect(b.left + 1.5f * density, b.top + 1.5f * density, b.right - 1.5f * density,
                    b.bottom - 1.5f * density);
            float x = b.left + 7 * density;
            if (b.height() >= 28 * density) {
                String battery = "";
                if (s.kind != Segments.NODATA && !Double.isNaN(s.socStart) && !Double.isNaN(s.socEnd)) {
                    battery = "   " + (s.est.isEmpty() && s.manual.isEmpty() ? "" : "~") + Math.round(s.socStart) + "→"
                            + Math.round(s.socEnd) + "%";
                }
                p.setTypeface(bold);
                p.setTextSize(11 * density);
                written.add(label(c, p, name + "  ·  " + duration(s.seconds()), x, b.top + 12.5f * density,
                        fill(s.kind), ink, density));
                p.setTypeface(Typeface.DEFAULT);
                p.setTextSize(9 * density);
                written.add(label(c, p, times + battery, x, b.top + 24 * density, fill(s.kind), ink, density));
            } else if (b.height() >= 12 * density) {
                p.setTypeface(bold);
                p.setTextSize(9 * density);
                written.add(label(c, p, name + "  " + times, x, b.centerY() + 3.2f * density, fill(s.kind), ink,
                        density));
                p.setTypeface(Typeface.DEFAULT);
            }
            c.restore();
        }

        for (Segments.Seg s : d.expected) {
            if (!off(s.kind)) continue;
            RectF q = planned(d, s, gx, width, top, h, density);
            if (q.height() < 28 * density) continue;
            boolean emergency = s.kind == Segments.EMERGENCY;
            String tag = (emergency ? s.note.toLowerCase(Locale.ROOT) + " "
                    : (s.kind == Segments.OUTAGE ? "planned " : "possible ")) + clock(s.start) + "–"
                    + clockEnd(s.end, d);
            p.setTypeface(bold);
            p.setTextSize(8 * density);
            float tw = p.measureText(tag) + 10 * density;
            // at the bottom of the planned time, else at its top; left out if both would cover a block's text
            for (float edge : new float[]{q.bottom - 14 * density, q.top + 2 * density}) {
                RectF chip = new RectF(q.right - tw - 5 * density, edge, q.right - 5 * density, edge + 12 * density);
                if (covers(written, chip)) continue;
                p.setColor(emergency ? Color.rgb(0x2f, 0x1f, 0x42) : Color.rgb(0x3b, 0x2c, 0x10));
                c.drawRoundRect(chip, 5 * density, 5 * density, p);
                p.setColor(emergency ? VIOLET : ORANGE);
                c.drawText(tag, chip.left + 5 * density, chip.bottom - 3.2f * density, p);
                break;
            }
            p.setTypeface(Typeface.DEFAULT);
        }

        if (now >= d.start && now < d.end) {
            float y = top + (float) ((now - d.start) / span) * h;
            p.setColor(Color.WHITE);
            c.drawRect(gx - 2 * density, y - 0.7f * density, width, y + 0.7f * density, p);
            c.drawCircle(gx - density, y, 3 * density, p);
        }
        return bmp;
    }

    private static int fill(int kind) {
        return kind == Segments.GRID ? GREEN : (kind == Segments.OUTAGE ? Color.rgb(0x3a, 0x1f, 0x23) : EMPTY);
    }

    private static RectF block(Day d, Segments.Seg s, float gx, int width, float top, float h, float density) {
        double span = d.end - d.start;
        float y0 = top + (float) ((s.start - d.start) / span) * h + density;
        float y1 = top + (float) ((s.end - d.start) / span) * h - density;
        return new RectF(gx + 3 * density, y0, width - 3 * density, Math.max(y1, y0 + 2 * density));
    }

    private static RectF planned(Day d, Segments.Seg s, float gx, int width, float top, float h, float density) {
        double span = d.end - d.start;
        return new RectF(gx + density, top + (float) ((s.start - d.start) / span) * h,
                width - density, top + (float) ((s.end - d.start) / span) * h);
    }

    /** Text with the paint's current size on a patch of `back`; returns the patch. */
    private static RectF label(Canvas c, Paint p, String text, float x, float baseline, int back, int ink,
                               float density) {
        Paint.FontMetrics fm = p.getFontMetrics();
        RectF patch = new RectF(x - 3 * density, baseline + fm.ascent, x + p.measureText(text) + 3 * density,
                baseline + fm.descent);
        p.setColor(back);
        c.drawRect(patch, p);
        p.setColor(ink);
        c.drawText(text, x, baseline, p);
        return patch;
    }

    private static boolean covers(List<RectF> written, RectF area) {
        for (RectF r : written) {
            if (RectF.intersects(r, area)) return true;
        }
        return false;
    }

    static Bitmap draw(Model m, int width, int height, float density, long now) {
        Bitmap bmp = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888);
        Canvas c = new Canvas(bmp);
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        int rows = Math.max(1, m.days.size());
        float axis = 13 * density;
        float rowH = (height - axis) / rows;
        float text = Math.max(7 * density, Math.min(11 * density, rowH * 0.42f));
        p.setTextSize(text);
        float left = p.measureText("Wed 30 ") + 2 * density;
        float right = p.measureText(" 24h 00m") + 2 * density;
        float barW = Math.max(10, width - left - right);

        p.setColor(MUTED);
        p.setTextSize(9 * density);
        for (int h = 0; h <= 24; h += 6) {
            float x = left + barW * h / 24f;
            p.setTextAlign(h == 0 ? Paint.Align.LEFT : (h == 24 ? Paint.Align.RIGHT : Paint.Align.CENTER));
            c.drawText(String.format(Locale.ROOT, "%02d", h), x, 9 * density, p);
        }
        SimpleDateFormat label = new SimpleDateFormat("EEE d", Locale.ENGLISH);
        for (int i = 0; i < m.days.size(); i++) {
            Day d = m.days.get(i);
            float top = axis + i * rowH;
            float gap = Math.max(1.5f * density, rowH * 0.12f);
            float usable = rowH - gap;
            float realH = Math.min(26 * density, usable * (m.hasSchedule ? 0.66f : 1f));
            float planH = m.hasSchedule ? Math.min(9 * density, usable * 0.26f) : 0;
            float y = top + (rowH - realH - planH - (m.hasSchedule ? usable * 0.08f : 0)) / 2;
            boolean future = d.start > now;
            bar(c, p, d, d.real, left, y, barW, realH, density, false);
            if (m.hasSchedule) {
                bar(c, p, d, d.expected, left, y + realH + usable * 0.08f, barW, planH, density, true);
            }
            if (now >= d.start && now < d.end) {
                float x = left + barW * (now - d.start) / (float) (d.end - d.start);
                p.setColor(TEXT);
                c.drawRect(x - density, y - density, x + density, y + realH + planH + usable * 0.08f + density, p);
            }
            p.setTextSize(text);
            p.setTextAlign(Paint.Align.LEFT);
            p.setColor(future ? MUTED : TEXT);
            float baseline = y + realH / 2 + text * 0.35f;
            c.drawText(label.format(new Date(d.start * 1000)), 0, baseline, p);
            p.setTextAlign(Paint.Align.RIGHT);
            double off = Segments.secondsOf(future ? d.planned : d.real, Segments.OUTAGE);
            p.setColor(future ? ORANGE : (off > 0 ? RED : MUTED));
            c.drawText(off > 0 ? duration(off) : "0", width, baseline, p);
        }
        return bmp;
    }

    private static void bar(Canvas c, Paint p, Day d, List<Segments.Seg> segs, float x, float y, float w, float h,
                            float density, boolean planned) {
        RectF all = new RectF(x, y, x + w, y + h);
        float radius = Math.min(4 * density, h / 2);
        Path clip = new Path();
        clip.addRoundRect(all, radius, radius, Path.Direction.CW);
        c.save();
        c.clipPath(clip);
        p.setColor(EMPTY);
        c.drawRect(all, p);
        for (Segments.Seg s : segs) {
            int color;
            if (planned) {
                if (s.kind == Segments.OUTAGE) color = ORANGE;
                else if (s.kind == Segments.EMERGENCY) color = VIOLET;
                else if (s.kind == Segments.MAYBE) color = Color.argb(110, 0xf5, 0x9e, 0x0b);
                else continue;
            } else {
                if (s.kind == Segments.NODATA) continue;
                color = s.kind == Segments.GRID ? GREEN : RED;
            }
            p.setColor(color);
            float a = x + w * (float) ((s.start - d.start) / (d.end - d.start));
            float b = x + w * (float) ((s.end - d.start) / (d.end - d.start));
            c.drawRect(a, y, Math.max(b, a + 1), y + h, p);
        }
        c.restore();
    }
}
