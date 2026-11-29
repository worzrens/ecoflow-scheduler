package com.ecoflowscheduler.widget;

import static org.junit.Assert.assertEquals;

import org.json.JSONArray;
import org.junit.Test;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Map;

public class ReadingsTest {
    private static Segments.Row row(long ts) {
        Segments.Row r = new Segments.Row();
        r.ts = ts;
        r.soc = 50;
        r.grid = 1;
        return r;
    }

    private static final long NOON = 1_795_953_600L;          // 2026-11-29 12:00:00 UTC

    @Test
    public void onlyChangedHoursAreSentWholeAndNamedByUtcHour() throws Exception {
        List<Segments.Row> rows = new ArrayList<>(Arrays.asList(row(NOON - 3600), row(NOON + 10), row(NOON + 40)));
        Map<String, Readings.Chunk> all = Readings.pending(rows, 0, NOON + 50);
        assertEquals("[2026-11-29T11.jsonl, 2026-11-29T12.jsonl]", all.keySet().toString());
        Map<String, Readings.Chunk> next = Readings.pending(rows, NOON + 10, NOON + 50);
        assertEquals("[2026-11-29T12.jsonl]", next.keySet().toString());
        String[] lines = next.get("2026-11-29T12.jsonl").text.split("\n");
        assertEquals(2, lines.length);                        // the whole hour, also what was sent before
        assertEquals(9, new JSONArray(lines[0]).length());
        assertEquals(NOON + 40, next.get("2026-11-29T12.jsonl").last);
        assertEquals(0, Readings.pending(rows, NOON + 40, NOON + 50).size());
    }

    @Test
    public void theFirstUploadGoesBackOneDayOnly() throws Exception {
        List<Segments.Row> rows = Arrays.asList(row(NOON - 3 * 86400), row(NOON));
        assertEquals(1, Readings.pending(rows, 0, NOON + 5).size());
    }
}
