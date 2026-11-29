package com.ecoflowscheduler.widget;

import org.json.JSONArray;
import org.json.JSONException;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TimeZone;

/**
 * The phone's own readings as the files the other installs read (see ecoflow_app/sync.py): one per UTC hour, one
 * JSON array per line [ts, soc, in, out, ac_in, ac_out, limit, temp, grid].
 */
final class Readings {
    static final long FIRST_UPLOAD = 86400;          // the first upload goes back one day at most (a commit per file)

    static final class Chunk {
        String text;
        long last;                                   // newest reading in it
    }

    private Readings() {
    }

    /** The files that changed since `upTo` (oldest first, name -> whole content). `rows` sorted by time. */
    static Map<String, Chunk> pending(List<Segments.Row> rows, long upTo, long now) throws JSONException {
        SimpleDateFormat hour = new SimpleDateFormat("yyyy-MM-dd'T'HH", Locale.ROOT);
        hour.setTimeZone(TimeZone.getTimeZone("UTC"));
        long since = Math.max(upTo, now - FIRST_UPLOAD);
        Map<Long, List<Segments.Row>> hours = new LinkedHashMap<>();
        for (Segments.Row r : rows) {
            hours.computeIfAbsent(r.ts / 3600, k -> new ArrayList<>()).add(r);
        }
        Map<String, Chunk> out = new LinkedHashMap<>();
        for (List<Segments.Row> list : hours.values()) {
            long last = list.get(list.size() - 1).ts;
            if (last <= since) continue;
            StringBuilder text = new StringBuilder();
            for (Segments.Row r : list) {
                text.append(new JSONArray().put(r.ts).put(Double.isNaN(r.soc) ? null : (Object) r.soc).put(r.in)
                        .put(r.out).put(r.acIn).put(r.acOut).put(r.limit).put(r.temp).put(r.mains() ? 1 : 0))
                        .append('\n');
            }
            Chunk c = new Chunk();
            c.text = text.toString();
            c.last = last;
            out.put(hour.format(new Date(last * 1000)) + ".jsonl", c);
        }
        return out;
    }
}
