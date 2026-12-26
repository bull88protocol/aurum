package com.sun.aurum.worker

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.text.SimpleDateFormat
import java.util.Locale
import java.util.TimeZone

/**
 * When the daily report fires. Two things are easy to get wrong and expensive to notice — the
 * weekend roll (a Saturday send would just repeat Friday's report under a Saturday date) and the
 * ET/DST arithmetic (a fixed UTC hour would drift an hour twice a year) — so both are pinned here.
 */
class DailyRefreshScheduleTest {

    private val et = TimeZone.getTimeZone("America/New_York")

    private fun at(etTime: String): Long =
        SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.US).apply { timeZone = et }.parse(etTime)!!.time

    /** The computed send time, rendered back in ET for readable assertions. */
    private fun nextSend(fromEt: String): String =
        SimpleDateFormat("EEE yyyy-MM-dd HH:mm", Locale.US).apply { timeZone = et }
            .format(DailyRefreshWorker.nextSendTimeMs(at(fromEt)))

    // ── Same-day vs next-day ──────────────────────────────────────────────────

    @Test
    fun `before 8 PM on a weekday sends the same evening`() {
        // Tue 2026-08-11, mid-session
        assertEquals("Tue 2026-08-11 20:00", nextSend("2026-08-11 14:30"))
    }

    @Test
    fun `after 8 PM on a weekday rolls to the next weekday`() {
        assertEquals("Wed 2026-08-12 20:00", nextSend("2026-08-11 20:30"))
    }

    @Test
    fun `exactly 8 PM does not skip the day`() {
        assertEquals("Tue 2026-08-11 20:00", nextSend("2026-08-11 20:00"))
    }

    // ── Weekend skip ──────────────────────────────────────────────────────────

    @Test
    fun `Friday evening rolls past the weekend to Monday`() {
        assertEquals("Mon 2026-08-17 20:00", nextSend("2026-08-14 21:00"))
    }

    @Test
    fun `Saturday sends on Monday, not Saturday`() {
        assertEquals("Mon 2026-08-17 20:00", nextSend("2026-08-15 09:00"))
        assertEquals("Mon 2026-08-17 20:00", nextSend("2026-08-15 23:00"))
    }

    @Test
    fun `Sunday sends on Monday`() {
        // Gold futures reopen at 6 PM on Sunday, but no US session has closed.
        assertEquals("Mon 2026-08-17 20:00", nextSend("2026-08-16 12:00"))
        assertEquals("Mon 2026-08-17 20:00", nextSend("2026-08-16 20:00"))
    }

    @Test
    fun `Friday before 8 PM still sends Friday`() {
        assertEquals("Fri 2026-08-14 20:00", nextSend("2026-08-14 10:00"))
    }

    // ── Holiday skip ──────────────────────────────────────────────────────────

    @Test
    fun `an exchange holiday is skipped like a weekend`() {
        assertEquals("Mon 2026-12-28 20:00", nextSend("2026-12-24 20:30"))   // Christmas Day is a Friday
        assertEquals("Tue 2026-09-08 20:00", nextSend("2026-09-07 09:00"))   // Labor Day
    }

    // ── The change from 6 PM ──────────────────────────────────────────────────

    @Test
    fun `a run left over from the 6 PM schedule waits for 8 PM`() {
        assertTrue(DailyRefreshWorker.isEarly(at("2026-12-28 18:00")))
        assertTrue(DailyRefreshWorker.isEarly(at("2026-12-28 19:59")))
    }

    @Test
    fun `an on-time or late run still sends`() {
        assertFalse(DailyRefreshWorker.isEarly(at("2026-12-28 20:00")))
        assertFalse(DailyRefreshWorker.isEarly(at("2026-12-28 23:30")))
        assertFalse(DailyRefreshWorker.isEarly(at("2026-12-29 08:00")))   // the phone was offline all night
        assertFalse(DailyRefreshWorker.isEarly(at("2026-12-26 19:00")))   // Saturday: the next send is Monday
    }

    // ── Daylight saving ───────────────────────────────────────────────────────

    @Test
    fun `send time tracks ET across the DST boundary, not a fixed UTC hour`() {
        val utc = SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.US)
            .apply { timeZone = TimeZone.getTimeZone("UTC") }

        // Summer (EDT, UTC-4): 20:00 ET == 00:00 UTC. Winter (EST, UTC-5): 01:00 UTC. Both fall after
        // the brief feed's evening run at 23:45 UTC (aws/deploy.sh), which is the point of 8 PM.
        assertEquals("2026-08-12 00:00", utc.format(DailyRefreshWorker.nextSendTimeMs(at("2026-08-11 09:00"))))
        assertEquals("2026-01-15 01:00", utc.format(DailyRefreshWorker.nextSendTimeMs(at("2026-01-14 09:00"))))
    }
}
