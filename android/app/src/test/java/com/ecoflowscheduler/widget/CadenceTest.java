package com.ecoflowscheduler.widget;

import static org.junit.Assert.assertEquals;

import org.junit.Test;

public class CadenceTest {
    @Test
    public void speedsUpFromTwentyPercentAndTopsOutAtTen() {
        assertEquals(30, Cadence.screenOn(50, false));
        assertEquals(30, Cadence.screenOn(20, false));
        assertEquals(20, Cadence.screenOn(15, false));
        assertEquals(10, Cadence.screenOn(10, false));
        assertEquals(10, Cadence.screenOn(1, false));
        assertEquals(0, Cadence.screenOff(21, false));
        assertEquals(300, Cadence.screenOff(20, false));
        assertEquals(180, Cadence.screenOff(15, false));
        assertEquals(60, Cadence.screenOff(3, false));
    }

    @Test
    public void onMainsOrUnknownNothingChanges() {
        assertEquals(30, Cadence.screenOn(5, true));
        assertEquals(0, Cadence.screenOff(5, true));
        assertEquals(30, Cadence.screenOn(Double.NaN, false));
        assertEquals(0, Cadence.screenOff(Double.NaN, false));
    }
}
