package com.ecoflowscheduler.widget;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.text.SpannableString;
import android.text.Spanned;
import android.text.style.ForegroundColorSpan;
import android.util.TypedValue;
import android.view.View;
import android.widget.RemoteViews;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

public class WidgetProvider extends AppWidgetProvider {
    private static final String RANGE = "com.ecoflowscheduler.widget.RANGE";
    private static final String REFRESH = "com.ecoflowscheduler.widget.REFRESH";
    private static final String DAY = "com.ecoflowscheduler.widget.DAY";
    static final long FLASH_MS = 2000;                    // how long a new "updated" time stays highlighted
    private static final long TURN_MS = 900, BUSY_TIMEOUT_MS = 60_000;
    private static boolean unflashPending;

    @Override
    public void onUpdate(Context ctx, AppWidgetManager manager, int[] ids) {
        inBackground(() -> {
            renderAll(ctx);
            // a new widget starts at the current time; later refreshes keep the position the user scrolled to
            Store store = new Store(ctx);
            for (int id : ids) {
                if (!store.get("scrolled" + id, "").isEmpty()) continue;
                scrollToNow(ctx, id);
                store.put("scrolled" + id, "1");
            }
        });
        RefreshJob.schedulePeriodic(ctx);
        RefreshJob.refreshNow(ctx);
        LiveService.update(ctx);
    }

    @Override
    public void onAppWidgetOptionsChanged(Context ctx, AppWidgetManager manager, int id, Bundle options) {
        inBackground(() -> {
            renderAll(ctx);
            scrollToNow(ctx, id);
        });
    }

    @Override
    public void onDisabled(Context ctx) {
        RefreshJob.cancel(ctx);
        LiveService.update(ctx);
    }

    @Override
    public void onReceive(Context ctx, Intent intent) {
        if (RANGE.equals(intent.getAction())) {
            Store store = new Store(ctx);
            int id = intent.getIntExtra("id", 0);
            store.setRange(id, intent.getIntExtra("value", 3));
            store.setDayBack(id, 0, Chart.midnight(System.currentTimeMillis() / 1000, 0));
            inBackground(() -> {
                renderAll(ctx);
                scrollToNow(ctx, id);
            });
        } else if (DAY.equals(intent.getAction())) {
            int id = intent.getIntExtra("id", 0);
            new Store(ctx).setDayBack(id, intent.getIntExtra("value", 0),
                    Chart.midnight(System.currentTimeMillis() / 1000, 0));
            inBackground(() -> {
                renderAll(ctx);
                scrollToNow(ctx, id);
            });
        } else if (REFRESH.equals(intent.getAction())) {
            new Store(ctx).put("busySince", String.valueOf(System.currentTimeMillis()));
            LiveService.update(ctx);                      // a tap is a moment Android allows starting it
            inBackground(() -> {
                renderAll(ctx);                           // spinner and green outline at once
                RefreshJob.schedulePeriodic(ctx);
                RefreshJob.refreshNow(ctx);
            });
        } else {
            super.onReceive(ctx, intent);
        }
    }

    private void inBackground(Runnable work) {
        PendingResult pending = goAsync();
        new Thread(() -> {
            try {
                work.run();
            } finally {
                if (pending != null) pending.finish();
            }
        }).start();
    }

    /** End the refresh animation (after at least one full turn) and highlight the "updated" time. */
    static void refreshDone(Context ctx) throws InterruptedException {
        Store store = new Store(ctx);
        long since = Long.parseLong(store.get("busySince", "0"));
        long left = since + TURN_MS - System.currentTimeMillis();
        if (left > 0) Thread.sleep(left);
        store.put("busySince", "0");
        store.put("timeReplay", "1");           // slide the time in again even if the minute did not change
        store.put("flashUntil", String.valueOf(System.currentTimeMillis() + FLASH_MS));
        renderAll(ctx);
    }

    /** Take the highlight of the time away again once it is over. */
    private static synchronized void unflashLater(Context ctx, long delay) {
        if (unflashPending) return;
        unflashPending = true;
        new Thread(() -> {
            try {
                Thread.sleep(delay);
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            }
            synchronized (WidgetProvider.class) {
                unflashPending = false;
            }
            renderAll(ctx);
        }).start();
    }

    static synchronized void renderAll(Context ctx) {
        AppWidgetManager manager = AppWidgetManager.getInstance(ctx);
        int[] ids = manager.getAppWidgetIds(new ComponentName(ctx, WidgetProvider.class));
        if (ids.length == 0) return;
        Store store = new Store(ctx);
        Repo.Data data = Repo.load(store);
        Updated updated = Updated.next(store, data);
        for (int id : ids) manager.updateAppWidget(id, views(ctx, manager, store, data, id, updated));
        manager.notifyAppWidgetViewDataChanged(ids, R.id.list);          // the day list redraws itself (DayService)
        if (updated.flashLeft > 0) unflashLater(ctx, updated.flashLeft + 100);
    }

    /**
     * The time in the footer: the newest reading. A new value slides in (the two texts of a ViewFlipper take turns)
     * and is shown green for a moment.
     */
    private static final class Updated {
        String text, previous;
        int slot;
        long flashLeft;
        boolean changed;          // slide the new value in; otherwise the flipper is left alone (no replay)

        static Updated next(Store store, Repo.Data data) {
            long now = System.currentTimeMillis();
            long today = Chart.midnight(now / 1000, 0);
            long at = data.rows.isEmpty() ? 0 : data.rows.get(data.rows.size() - 1).ts;
            boolean failed = !store.get("repoError", "").isEmpty() || !store.get("liveError", "").isEmpty();
            String text = (failed ? "⚠ " : "") + (at == 0 ? ""
                    : new SimpleDateFormat(at >= today ? "HH:mm" : "d.MM HH:mm", Locale.ROOT).format(new Date(at * 1000)));
            Updated u = new Updated();
            u.slot = Integer.parseInt(store.get("timeSlot", "0"));
            String shown = store.get("timeShown", "");
            u.changed = !text.equals(shown) || "1".equals(store.get("timeReplay", ""));
            if (u.changed) {
                store.put("timeReplay", "");
                u.slot ^= 1;
                store.put("timeSlot", String.valueOf(u.slot));
                store.put("timeShown", text);
                store.put("timeBefore", shown);
                store.put("flashUntil", String.valueOf(now + FLASH_MS));
            }
            u.text = text;
            u.previous = store.get("timeBefore", "");
            u.flashLeft = Math.max(0, Long.parseLong(store.get("flashUntil", "0")) - now);
            return u;
        }
    }

    /** Move the day list to the current time (a past day: to its start). */
    private static void scrollToNow(Context ctx, int id) {
        Store store = new Store(ctx);
        int days = store.range(id);
        if (days == 7) return;
        try {
            Thread.sleep(700);                    // the list has to receive its items before it can be scrolled
        } catch (InterruptedException e) {
            return;
        }
        long now = System.currentTimeMillis() / 1000;
        Chart.Day day = Chart.selected(Chart.model(Repo.load(store), days, now), days,
                store.dayBack(id, Chart.midnight(now, 0)));
        RemoteViews v = new RemoteViews(ctx.getPackageName(), R.layout.widget);
        v.setScrollPosition(R.id.list, DayView.positionFor(day, DayView.slices(days), now));
        AppWidgetManager.getInstance(ctx).partiallyUpdateAppWidget(id, v);
    }

    private static PendingIntent broadcast(Context ctx, String action, int id, int value) {
        Intent i = new Intent(ctx, WidgetProvider.class).setAction(action).putExtra("id", id).putExtra("value", value)
                .setData(Uri.parse("ecoflow://widget/" + id + "/" + action + "/" + value));   // one PendingIntent each
        return PendingIntent.getBroadcast(ctx, 0, i, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    private static void figure(RemoteViews v, int caption, int value, String name, String text, int color, boolean narrow) {
        v.setTextViewText(caption, name);
        v.setTextViewText(value, text);
        v.setTextColor(value, color);
        v.setTextViewTextSize(value, TypedValue.COMPLEX_UNIT_SP, narrow ? 10.5f : 13f);
    }

    private static RemoteViews views(Context ctx, AppWidgetManager manager, Store store, Repo.Data data, int id,
                                     Updated updated) {
        RemoteViews v = new RemoteViews(ctx.getPackageName(), R.layout.widget);
        long now = System.currentTimeMillis() / 1000;
        long today = Chart.midnight(now, 0);
        int days = store.range(id);
        boolean setUp = store.configured() || store.liveConfigured();

        Bundle o = manager.getAppWidgetOptions(id);
        float density = ctx.getResources().getDisplayMetrics().density;
        int widthDp = o.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_WIDTH, 320);
        int heightDp = o.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT, 340);
        boolean narrow = widthDp < 300;

        Header head = Header.of(data.rows, now);
        v.setTextViewText(R.id.battery, head.battery);
        v.setTextViewText(R.id.state, setUp ? head.state : "Tap to set up");
        v.setTextColor(R.id.state, setUp ? head.stateColor : Header.GREEN);
        figure(v, R.id.cap_in, R.id.val_in, narrow ? "IN" : "INPUT", head.input, head.inputColor, narrow);
        figure(v, R.id.cap_chg, R.id.val_chg, narrow ? "CHG" : "CHARGING", head.charging, head.chargingColor, narrow);
        figure(v, R.id.cap_out, R.id.val_out, narrow ? "OUT" : "OUTPUT", head.output, head.outputColor, narrow);
        figure(v, R.id.cap_lim, R.id.val_lim, narrow ? "MAX" : "LIMIT", head.limit, head.limitColor, narrow);

        // 1d = today (the list goes on with tomorrow), 3d = one of the last three days (arrows), 7d = one row per day
        Chart.Model m = Chart.model(data, days, now);
        boolean vertical = days != 7, browse = days == 3;
        int back = browse ? Math.max(0, Math.min(2, store.dayBack(id, today))) : 0;
        Chart.Day day = vertical ? Chart.selected(m, days, back) : null;
        double off = m.realOutage, planned = m.plannedOutage, estimated = m.estimated;
        boolean hasSchedule = m.hasSchedule;
        if (day != null) {
            off = Segments.secondsOf(day.real, Segments.OUTAGE);
            planned = Segments.secondsOf(day.planned, Segments.OUTAGE);
            hasSchedule = !day.planned.isEmpty();
            estimated = 0;
            for (Segments.Seg s : day.real) {
                if (s.kind != Segments.OUTAGE) continue;
                for (double[] x : s.est) estimated += x[1] - x[0];
            }
        }
        v.setTextViewText(R.id.off, "No power " + (estimated >= 60 ? "~" : "") + Chart.duration(off));
        v.setViewVisibility(R.id.off, off >= 60 ? View.VISIBLE : View.GONE);     // nothing to say without an outage
        Segments.Seg emergency = Chart.emergencyAt(data, now);
        v.setTextViewText(R.id.planned, emergency != null
                ? (narrow ? "Emergency " : emergency.note + " ") + "till " + Chart.clockOrDate(emergency.end, today)
                : (hasSchedule ? "Planned " + Chart.duration(planned) : "No schedule"));
        v.setTextColor(R.id.planned, emergency != null ? Chart.VIOLET : 0xFFFFA629);
        v.setTextViewText(R.id.date, day != null
                ? new SimpleDateFormat("EEE d MMM", Locale.ENGLISH).format(new Date(day.start * 1000)) : "7 days");

        v.setViewVisibility(R.id.prev, browse ? View.VISIBLE : View.GONE);
        v.setViewVisibility(R.id.next, browse ? View.VISIBLE : View.GONE);
        v.setViewVisibility(R.id.dots, browse ? View.VISIBLE : View.GONE);
        if (browse) {
            SpannableString dots = new SpannableString("●  ●  ●");           // oldest ... today
            int selected = (2 - back) * 3;
            dots.setSpan(new ForegroundColorSpan(Header.GREEN), selected, selected + 1, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            v.setTextViewText(R.id.dots, dots);
            v.setTextColor(R.id.prev, back < 2 ? Header.TEXT : Header.OFF);
            v.setTextColor(R.id.next, back > 0 ? Header.TEXT : Header.OFF);
            v.setOnClickPendingIntent(R.id.prev, broadcast(ctx, DAY, id, Math.min(2, back + 1)));
            v.setOnClickPendingIntent(R.id.next, broadcast(ctx, DAY, id, Math.max(0, back - 1)));
        }

        v.setViewVisibility(R.id.list, vertical ? View.VISIBLE : View.GONE);
        v.setViewVisibility(R.id.chart, vertical ? View.GONE : View.VISIBLE);
        if (vertical) {                           // scrolling list of 3 hour slices
            Intent slices = new Intent(ctx, DayService.class).putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, id);
            slices.setData(Uri.parse(slices.toUri(Intent.URI_INTENT_SCHEME)));        // one list per widget
            v.setRemoteAdapter(R.id.list, slices);
            // taps on list items fill into this template, so it has to be mutable (it names our own activity)
            int mutable = Build.VERSION.SDK_INT >= Build.VERSION_CODES.S ? PendingIntent.FLAG_MUTABLE : 0;
            v.setPendingIntentTemplate(R.id.list, PendingIntent.getActivity(ctx, 2,
                    new Intent(ctx, MainActivity.class).putExtra("tab", setUp ? "statistics" : "settings"),
                    PendingIntent.FLAG_UPDATE_CURRENT | mutable));
        } else {
            int width = Math.min(1000, Math.max(200, Math.round((widthDp - 24) * density)));
            int height = Math.min(1200, Math.max(80, Math.round((heightDp - 24 - 104) * density)));
            v.setImageViewBitmap(R.id.chart, Chart.draw(m, width, height, density, now));
        }

        int[] chips = {R.id.range1, R.id.range3, R.id.range7};
        int[] values = {1, 3, 7};
        for (int i = 0; i < chips.length; i++) {
            boolean on = values[i] == days;
            v.setInt(chips[i], "setBackgroundResource", on ? R.drawable.chip_on : R.drawable.chip);
            v.setTextColor(chips[i], on ? 0xFF06130C : 0xFF8B93A1);
            v.setOnClickPendingIntent(chips[i], broadcast(ctx, RANGE, id, values[i]));
        }
        v.setOnClickPendingIntent(R.id.refresh, broadcast(ctx, REFRESH, id, 0));
        v.setOnClickPendingIntent(R.id.root, PendingIntent.getActivity(ctx, setUp ? 1 : 0,
                new Intent(ctx, MainActivity.class).putExtra("tab", setUp ? "dashboard" : "settings"),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE));

        boolean busy = System.currentTimeMillis() - Long.parseLong(store.get("busySince", "0")) < BUSY_TIMEOUT_MS;
        v.setInt(R.id.refresh, "setBackgroundResource", busy ? R.drawable.chip_busy : R.drawable.chip);
        v.setViewVisibility(R.id.refresh_icon, busy ? View.GONE : View.VISIBLE);
        v.setViewVisibility(R.id.refresh_spin, busy ? View.VISIBLE : View.GONE);

        int[] times = {R.id.updated_a, R.id.updated_b};
        for (int i = 0; i < times.length; i++) {
            // while nothing changes both texts hold the value, so it is right whichever of them is showing
            boolean current = !updated.changed || i == updated.slot;
            v.setTextViewText(times[i], current ? updated.text : updated.previous);
            v.setTextColor(times[i], current && updated.flashLeft > 0 ? Header.GREEN : Header.MUTED);
        }
        if (updated.changed) v.setDisplayedChild(R.id.updated, updated.slot);
        return v;
    }
}
