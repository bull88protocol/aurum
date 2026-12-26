package com.sun.aurum.domain

import org.junit.Assert.assertEquals
import org.junit.Test
import java.time.DayOfWeek
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId

/** A brief that takes a holiday for a session describes a day that never traded. */
class MarketCalendarTest {

    /** The exchange's published full-day closures. */
    private val published = mapOf(
        2026 to "01-01 01-19 02-16 04-03 05-25 06-19 07-03 09-07 11-26 12-25",
        2027 to "01-01 01-18 02-15 03-26 05-31 06-18 07-05 09-06 11-25 12-24",
        2028 to "01-17 02-21 04-14 05-29 06-19 07-04 09-04 11-23 12-25",
    )

    @Test
    fun `weekday closures match the exchange's published holidays`() {
        for ((year, days) in published) {
            val closed = generateSequence(LocalDate.of(year, 1, 1)) { it.plusDays(1) }.takeWhile { it.year == year }
                .filter { it.dayOfWeek !in listOf(DayOfWeek.SATURDAY, DayOfWeek.SUNDAY) && !MarketCalendar.isSession(it.toString()) }
                .joinToString(" ") { it.toString().drop(5) }
            assertEquals("$year", days, closed)
        }
    }

    @Test
    fun `weekends are never sessions`() {
        assertEquals(false, MarketCalendar.isSession("2026-12-26"))
        assertEquals(false, MarketCalendar.isSession("2026-12-27"))
    }

    private fun sessions(et: String) =
        MarketCalendar.sessionsAt(LocalDateTime.parse(et).atZone(ZoneId.of("America/New_York")).toInstant().toEpochMilli())

    @Test
    fun `the last and next sessions skip a holiday`() {
        assertEquals("2026-12-24" to "2026-12-28", sessions("2026-12-25T18:45"))   // Christmas Day, a Friday
        assertEquals("2026-12-24" to "2026-12-28", sessions("2026-12-28T09:45"))   // Monday, before the close
        assertEquals("2026-12-28" to "2026-12-29", sessions("2026-12-28T18:45"))
        assertEquals("2026-11-25" to "2026-11-27", sessions("2026-11-26T12:00"))   // Thanksgiving
    }

    @Test
    fun `a session counts as closed from 4 PM ET, summer and winter`() {
        assertEquals("2026-08-10" to "2026-08-11", sessions("2026-08-11T15:59"))
        assertEquals("2026-08-11" to "2026-08-12", sessions("2026-08-11T16:00"))
        assertEquals("2026-12-22" to "2026-12-23", sessions("2026-12-23T15:59"))
        assertEquals("2026-12-23" to "2026-12-24", sessions("2026-12-23T16:00"))
    }
}
