package com.sun.aurum.domain

import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.Instant
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import kotlinx.datetime.isoDayNumber
import kotlinx.datetime.plus
import kotlinx.datetime.toLocalDateTime

/**
 * US trading days: weekdays minus the exchange's full-day holidays, worked out by rule. A one-off
 * closure (a day of mourning) can't be known in advance and counts as a session.
 *
 * Keep in step with `holidays` in aws/brief-feed/gb.py. The hosted brief and a brief from a user's
 * own key have to cover the same sessions. Dates go in and out as ISO strings ("2026-12-24").
 */
object MarketCalendar {

    private const val CLOSE_HOUR_ET = 16

    fun isSession(isoDate: String): Boolean = isSession(LocalDate.parse(isoDate))

    /** The last session that has closed at [epochMs] and the one after it. */
    fun sessionsAt(epochMs: Long): Pair<String, String> {
        val now = Instant.fromEpochMilliseconds(epochMs).toLocalDateTime(TimeZone.of("America/New_York"))
        val last = if (isSession(now.date) && now.hour >= CLOSE_HOUR_ET) now.date else next(now.date, -1)
        return last.toString() to next(last, 1).toString()
    }

    private fun isSession(d: LocalDate) = d.dayOfWeek.isoDayNumber <= 5 && d !in holidays(d.year)

    private fun next(from: LocalDate, step: Int): LocalDate {
        var d = from.plus(step, DateTimeUnit.DAY)
        while (!isSession(d)) d = d.plus(step, DateTimeUnit.DAY)
        return d
    }

    private fun holidays(year: Int): Set<LocalDate> {
        /** The [n]th [weekday] (1 = Monday) of [month]. */
        fun nth(month: Int, weekday: Int, n: Int): LocalDate {
            val first = LocalDate(year, month, 1)
            return first.plus((weekday - first.dayOfWeek.isoDayNumber + 7) % 7 + 7 * (n - 1), DateTimeUnit.DAY)
        }
        /** A Saturday holiday is kept on Friday, a Sunday one on Monday. */
        fun observed(month: Int, day: Int): LocalDate {
            val d = LocalDate(year, month, day)
            return d.plus(when (d.dayOfWeek.isoDayNumber) { 6 -> -1; 7 -> 1; else -> 0 }, DateTimeUnit.DAY)
        }
        val out = mutableSetOf(
            nth(1, 1, 3),                                  // Martin Luther King Jr. Day
            nth(2, 1, 3),                                  // Presidents' Day
            easter(year).plus(-2, DateTimeUnit.DAY),       // Good Friday
            nth(6, 1, 1).plus(-7, DateTimeUnit.DAY),       // Memorial Day, the last Monday of May
            observed(6, 19),
            observed(7, 4),
            nth(9, 1, 1),                                  // Labor Day
            nth(11, 4, 4),                                 // Thanksgiving
            observed(12, 25),
        )
        // The exchange doesn't move a Saturday New Year's Day to December 31.
        if (LocalDate(year, 1, 1).dayOfWeek.isoDayNumber != 6) out += observed(1, 1)
        return out
    }

    /** Easter Sunday (the anonymous Gregorian algorithm). */
    private fun easter(year: Int): LocalDate {
        val a = year % 19
        val b = year / 100
        val c = year % 100
        val h = (19 * a + b - b / 4 - (b - (b + 8) / 25 + 1) / 3 + 15) % 30
        val k = (32 + 2 * (b % 4) + 2 * (c / 4) - h - c % 4) % 7
        val m = h + k - 7 * ((a + 11 * h + 22 * k) / 451) + 114
        return LocalDate(year, m / 31, m % 31 + 1)
    }
}
