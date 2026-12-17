package com.ecoflowscheduler.widget;

import android.content.Context;

/** One full refresh: the unit's live state, then the repository. Each part may fail without stopping the other. */
final class Refresher {
    private Refresher() {
    }

    /** `asked` = the user wants it now: new readings are uploaded without waiting for their turn. */
    static synchronized String run(Context ctx, boolean asked) {
        Store store = new Store(ctx);
        StringBuilder problems = new StringBuilder();
        String live = live(store);
        if (!live.isEmpty()) problems.append("Live: ").append(live).append('\n');
        if (store.configured()) {
            String error = repository(store, asked);
            if (!error.isEmpty()) problems.append("Repository: ").append(error).append('\n');
        }
        return problems.toString().trim();
    }

    /** One reading from the unit, if the account is set up. Returns the problem, or "". */
    static synchronized String live(Store store) {
        if (!store.liveConfigured()) return "";
        try {
            store.addLive(EcoFlow.readOnce(store.get("host", "api-e.ecoflow.com"), store.get("email", ""),
                    store.secret("password"), store.get("sn", "")));
            store.put("liveError", "");
            return "";
        } catch (Exception e) {      // any failure is shown to the user, the cached data stays
            store.put("liveError", message(e));
            return message(e);
        }
    }

    /** Download what changed in the repository and upload what is new here. Returns the download problem, or "". */
    static String repository(Store store, boolean asked) {
        try {
            Repo.sync(store);
            store.put("repoAt", String.valueOf(System.currentTimeMillis() / 1000));
            store.put("repoError", "");
            Repo.pushMarks(store);              // retried here until it works; problems are shown in the app
            Repo.pushReadings(store, asked);
            return "";
        } catch (Exception e) {
            store.put("repoError", message(e));
            return message(e);
        }
    }

    static String message(Exception e) {
        String m = e.getMessage();
        return m == null || m.isEmpty() ? e.getClass().getSimpleName() : m;
    }
}
