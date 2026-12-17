package com.ecoflowscheduler.widget;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;

import java.util.List;

/** Background refresh. Android allows a periodic job every 15 minutes at most (and may delay it to save battery). */
public class RefreshJob extends JobService {
    private static final int PERIODIC = 1, ONCE = 2, LOW = 3;

    static void schedulePeriodic(Context ctx) {
        JobScheduler s = ctx.getSystemService(JobScheduler.class);
        if (s.getPendingJob(PERIODIC) != null) return;
        s.schedule(new JobInfo.Builder(PERIODIC, new ComponentName(ctx, RefreshJob.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPeriodic(15 * 60 * 1000L)
                .setPersisted(true)
                .build());
    }

    static void refreshNow(Context ctx) {
        ctx.getSystemService(JobScheduler.class).schedule(
                new JobInfo.Builder(ONCE, new ComponentName(ctx, RefreshJob.class))
                        .setOverrideDeadline(0)          // also without network: it fails quickly and ends the spinner
                        .build());
    }

    /**
     * While the battery is low and the unit has no mains: one more reading soon, also with the screen off. Android may
     * delay it to save power. Does nothing otherwise.
     */
    static void watchLow(Context ctx) {
        List<Segments.Row> rows = Repo.load(new Store(ctx)).rows;
        if (rows.isEmpty() || !LiveService.wanted(ctx)) return;
        Segments.Row last = rows.get(rows.size() - 1);
        int in = Cadence.screenOff(last.soc, last.mains());
        if (in == 0) return;
        ctx.getSystemService(JobScheduler.class).schedule(
                new JobInfo.Builder(LOW, new ComponentName(ctx, RefreshJob.class))
                        .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                        .setMinimumLatency(in * 1000L)
                        .setOverrideDeadline(in * 2000L)
                        .build());
    }

    static void cancel(Context ctx) {
        ctx.getSystemService(JobScheduler.class).cancelAll();
    }

    @Override
    public boolean onStartJob(JobParameters params) {
        new Thread(() -> {
            Context ctx = getApplicationContext();
            try {
                if (params.getJobId() == LOW) Refresher.live(new Store(ctx));       // just the unit: it is frequent
                else Refresher.run(ctx, params.getJobId() == ONCE);
                if (params.getJobId() == ONCE) WidgetProvider.refreshDone(ctx);
                else WidgetProvider.renderAll(ctx);
                Thread.sleep(WidgetProvider.FLASH_MS + 500);       // stay alive until the highlight is removed
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            } finally {
                jobFinished(params, false);
                watchLow(ctx);                  // after finishing: scheduling a running job's own id would stop it
            }
        }).start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        return false;
    }
}
