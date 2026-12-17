package com.ecoflowscheduler.widget;

/**
 * How often to read the unit. Without mains the reading matters more the emptier the battery is (and the unit's
 * percentage can fall much faster near the end than before): from 20 % the interval shrinks, at 10 % and below it is at
 * its shortest. Pure Java, see CadenceTest.
 */
final class Cadence {
    static final double LOW_FROM = 20, LOW_FULL = 10;
    static final int NORMAL = 30, FASTEST = 10;                      // screen on, seconds
    static final int OFF_SLOWEST = 300, OFF_FASTEST = 60;            // screen off, only while low

    private Cadence() {
    }

    static boolean low(double soc, boolean mains) {
        return !mains && soc <= LOW_FROM;                            // an unknown level (NaN) is not low
    }

    /** 0 at 20 %, 1 at 10 % and below. */
    private static double urgency(double soc) {
        return Math.max(0, Math.min(1, (LOW_FROM - soc) / (LOW_FROM - LOW_FULL)));
    }

    static int screenOn(double soc, boolean mains) {
        return low(soc, mains) ? (int) Math.round(NORMAL - (NORMAL - FASTEST) * urgency(soc)) : NORMAL;
    }

    /** 0 = nothing extra: the 15-minute job is enough. */
    static int screenOff(double soc, boolean mains) {
        return low(soc, mains) ? (int) Math.round(OFF_SLOWEST - (OFF_SLOWEST - OFF_FASTEST) * urgency(soc)) : 0;
    }
}
