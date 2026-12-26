package com.sun.aurum.domain.gold

import com.sun.aurum.model.Candle
import com.sun.aurum.model.CbQuarter
import com.sun.aurum.model.FredObs
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Locale
import java.util.TimeZone

/**
 * Pure-JVM tests for the Gold Index engine. The engine has no Android deps, so it runs as a
 * fast unit test. The headline guard here is P0-3: the CSV "full history" must stay DAILY —
 * the old `range=max` fetch silently returned monthly/quarterly bars.
 */
class GoldIndexEngineTest {

    private val ny = TimeZone.getTimeZone("America/New_York")
    private val fmt = SimpleDateFormat("yyyy-MM-dd", Locale.US).apply { timeZone = ny }

    /** n consecutive daily calendar dates (NY tz) as (epochMs at noon, "yyyy-MM-dd"). */
    private fun dailyDates(n: Int): List<Pair<Long, String>> {
        val cal = Calendar.getInstance(ny).apply {
            set(2016, Calendar.JANUARY, 1, 12, 0, 0); set(Calendar.MILLISECOND, 0)
        }
        return (0 until n).map {
            val pair = cal.timeInMillis to fmt.format(cal.time)
            cal.add(Calendar.DAY_OF_YEAR, 1)
            pair
        }
    }

    private fun candles(dates: List<Pair<Long, String>>, close: (Int) -> Double): List<Candle> =
        dates.mapIndexed { i, (ms, _) ->
            val c = close(i)
            Candle(open = c, high = c * 1.01, low = c * 0.99, close = c, volume = 1_000_000L, datetimeMs = ms)
        }

    private fun obs(dates: List<Pair<Long, String>>, value: (Int) -> Double): List<FredObs> =
        dates.mapIndexed { i, (_, s) -> FredObs(s, value(i)) }

    // ── toLabel thresholds ──────────────────────────────────────────────────
    @Test fun toLabel_thresholds() {
        assertEquals("BULLISH", GoldIndexEngine.toLabel(70f))
        assertEquals("NEUTRAL", GoldIndexEngine.toLabel(69.9f))
        assertEquals("NEUTRAL", GoldIndexEngine.toLabel(45f))
        assertEquals("BEARISH", GoldIndexEngine.toLabel(44.9f))
    }

    // The spot composite is a nowcast: its headline speaks conditions (HOT/MIXED/WEAK), never
    // direction — the backtest showed composite >= 70 preceded NEGATIVE mean 3M returns, so a
    // "BULLISH" spot label promised the opposite of the data. Direction = Forward Signal only.
    @Test fun composite_headline_uses_conditions_vocabulary() {
        assertEquals("HOT", GoldIndexEngine.toConditionsLabel(70f))
        assertEquals("MIXED", GoldIndexEngine.toConditionsLabel(69.9f))
        assertEquals("MIXED", GoldIndexEngine.toConditionsLabel(45f))
        assertEquals("WEAK", GoldIndexEngine.toConditionsLabel(44.9f))

        val dates = dailyDates(80)
        val report = GoldIndexEngine.compute(
            GoldIndexEngine.Inputs(gldCandles = candles(dates) { 100.0 + it }, dxyCandles = emptyList(),
                realYield = emptyList(), inflation = emptyList())
        )
        assertTrue("composite label must be conditions vocabulary, was '${report.compositeLabel}'",
            report.compositeLabel in setOf("HOT", "MIXED", "WEAK"))
        // components and the forward signal keep directional labels
        assertTrue(report.components.all { it.label in setOf("BULLISH", "NEUTRAL", "BEARISH", "N/A") })
        assertTrue(report.forwardLabel in setOf("BULLISH", "NEUTRAL", "BEARISH"))
    }

    // ── scoreTechnical direction ────────────────────────────────────────────
    @Test fun scoreTechnical_uptrend_is_bullish() {
        val s = GoldIndexEngine.scoreTechnical((0 until 260).map { 100.0 + it })   // strictly rising
        assertTrue("uptrend should be bullish, was ${s.score}", s.score >= 70f)
        assertEquals("BULLISH", s.label)
    }

    @Test fun scoreTechnical_downtrend_is_bearish() {
        val s = GoldIndexEngine.scoreTechnical((0 until 260).map { 360.0 - it })   // strictly falling
        assertTrue("downtrend should be bearish, was ${s.score}", s.score < 45f)
        assertEquals("BEARISH", s.label)
    }

    // ── P0-3: CSV history stays DAILY (one row per day after a 50-bar warmup) ─
    @Test fun computeHistoricalFull_is_daily_and_well_formed() {
        val n = 300
        val dates = dailyDates(n)
        val gld = candles(dates) { 150.0 + 20.0 * Math.sin(it / 15.0) + it * 0.05 }
        val dxy = candles(dates) { 100.0 + 5.0 * Math.sin(it / 25.0) }
        val ry  = obs(dates) { 1.0 + 0.5 * Math.sin(it / 20.0) }
        val inf = obs(dates) { 2.2 + 0.2 * Math.sin(it / 18.0) }

        val rows = GoldIndexEngine.computeHistoricalFull(
            GoldIndexEngine.Inputs(gldCandles = gld, dxyCandles = dxy, realYield = ry, inflation = inf)
        )

        // Daily contract: exactly one row per candle after the 50-bar warmup. If the input were
        // monthly (the old range=max bug), 300 bars would be ~25 years and this would collapse.
        assertEquals(n - 50, rows.size)

        for (i in rows.indices) {
            val r = rows[i]
            assertTrue("composite in [0,100], was ${r.composite}", r.composite in 0f..100f)
            assertTrue("technical present on daily data", r.technical != null)
            assertTrue("real yield present", r.realYield != null)
            assertTrue("usd present", r.usd != null)
            assertTrue("inflation present", r.inflation != null)
            if (i > 0) assertTrue("dates strictly ascending", rows[i].dateMs > rows[i - 1].dateMs)
        }

        // CSV = 2 comment lines + 1 header + one line per row.
        val csv = GoldIndexEngine.toCsv(rows).trim().lines()
        assertTrue(csv[0].startsWith("# Gold Index History"))
        assertTrue(csv[2].startsWith("Date,Gold Index,Real Yield Score,USD Score,Central Bank Score"))
        assertEquals(3 + rows.size, csv.size)
    }

    // ── Perf canary: full daily history (~5.5k bars) must not stall the CSV export. ─
    @Test fun computeHistoricalFull_scales_to_full_history() {
        val n = 5500                                   // ~ GLD daily bars since 2004
        val dates = dailyDates(n)
        val gld = candles(dates) { 80.0 + 40.0 * Math.sin(it / 200.0) + it * 0.03 }
        val dxy = candles(dates) { 95.0 + 10.0 * Math.sin(it / 300.0) }
        val ry  = obs(dates) { 0.8 + 0.6 * Math.sin(it / 250.0) }
        val inf = obs(dates) { 2.0 + 0.3 * Math.sin(it / 220.0) }

        val t0 = System.nanoTime()
        val rows = GoldIndexEngine.computeHistoricalFull(
            GoldIndexEngine.Inputs(gldCandles = gld, dxyCandles = dxy, realYield = ry, inflation = inf)
        )
        val ms = (System.nanoTime() - t0) / 1_000_000
        println("computeHistoricalFull($n) -> ${rows.size} rows in ${ms}ms")
        assertEquals(n - 50, rows.size)
        assertTrue("CSV history generation too slow at full scale: ${ms}ms", ms < 15_000)
    }

    // ── P1-1: Central Bank publication lag is look-ahead-free ───────────────
    @Test fun cb_effectiveYear_has_no_lookahead() {
        // WGC publishes year Y in ~Q1 of Y+1: from April Y+1 the latest KNOWN full year is Y.
        assertEquals(2024, GoldIndexEngine.cbEffectiveYear(2025, 6))   // Jun 2025 -> 2024 actual
        assertEquals(2024, GoldIndexEngine.cbEffectiveYear(2025, 4))   // Apr: 2024 just published
        assertEquals(2023, GoldIndexEngine.cbEffectiveYear(2025, 3))   // Mar: 2024 not out yet
        assertEquals(2023, GoldIndexEngine.cbEffectiveYear(2024, 12))
        // A point in time never consumes a figure published later: eff year always precedes as-of.
        for (y in 2012..2030) for (m in 1..12)
            assertTrue("eff year must precede as-of year", GoldIndexEngine.cbEffectiveYear(y, m) < y)
    }

    @Test fun cb_tonnes_track_published_year() {
        assertEquals(1045.0, GoldIndexEngine.cbTonnesEffective(2025, 6), 0.0)   // 2024 actual
        assertEquals(1037.0, GoldIndexEngine.cbTonnesEffective(2025, 2), 0.0)   // 2023 actual
        assertEquals(863.0, GoldIndexEngine.cbTonnesEffective(2026, 6), 0.0)    // 2025 actual (WGC)
    }

    @Test fun cb_score_anchors_are_monotonic_and_clamped() {
        assertEquals(10f, GoldIndexEngine.cbScoreFromTonnes(-500.0))   // net-selling clamp
        assertEquals(95f, GoldIndexEngine.cbScoreFromTonnes(2000.0))   // record-buying clamp
        var prev = GoldIndexEngine.cbScoreFromTonnes(-200.0)
        var t = -100.0
        while (t <= 1400.0) {
            val s = GoldIndexEngine.cbScoreFromTonnes(t)
            assertTrue("score must be non-decreasing in tonnes at $t ($prev -> $s)", s >= prev - 1e-4f)
            prev = s; t += 50.0
        }
    }

    // ── P1-1c: no-dominance guardrail halves CB weight when it is the only macro voice ──
    @Test fun guardrail_caps_cb_when_no_fred_or_dxy() {
        val dates = dailyDates(80)
        val gld = candles(dates) { 100.0 + it }            // rising -> Technical available
        val report = GoldIndexEngine.compute(
            GoldIndexEngine.Inputs(gldCandles = gld, dxyCandles = emptyList(), realYield = emptyList(), inflation = emptyList())
        )
        // Only CB + Technical available; CB weight halved (0.22 -> 0.11).
        val cal = Calendar.getInstance(ny)
        val cb = GoldIndexEngine.cbScoreFromTonnes(
            GoldIndexEngine.cbTonnesEffective(cal.get(Calendar.YEAR), cal.get(Calendar.MONTH) + 1)
        )
        val tech = GoldIndexEngine.scoreTechnical(gld.map { it.close }).score
        val capped   = (cb * 0.11f + tech * 0.12f) / 0.23f
        val uncapped = (cb * 0.22f + tech * 0.12f) / 0.34f
        assertEquals(capped, report.compositeScore, 0.1f)
        assertTrue("guardrail should pull the headline off the CB-dominated value", capped <= uncapped + 1e-3f)
    }

    // ── P1-1: live quarterly feed — trailing-12-month sum + publication lag (no look-ahead) ──
    private val cbQ = listOf(
        CbQuarter(2024, 1, 290.0), CbQuarter(2024, 2, 184.0), CbQuarter(2024, 3, 186.0),
        CbQuarter(2024, 4, 333.0), CbQuarter(2025, 1, 244.0), CbQuarter(2025, 2, 166.0),
    )

    @Test fun cb_quarterly_ttm_respects_publication_lag() {
        // Quarter q publishes ~6 weeks after it ends: Q1->May, Q2->Aug, Q3->Nov, Q4->Feb(next yr).
        // As of Apr 2025, 2025-Q1 (pub May) is NOT out yet -> trailing 4 = all of 2024.
        assertEquals(290.0 + 184 + 186 + 333, GoldIndexEngine.cbTonnesFromQuarterly(cbQ, 2025, 4)!!, 1e-6)
        // As of Jun 2025, 2025-Q1 is out -> trailing 4 = 2024 Q2..Q4 + 2025 Q1.
        assertEquals(184.0 + 186 + 333 + 244, GoldIndexEngine.cbTonnesFromQuarterly(cbQ, 2025, 6)!!, 1e-6)
        // As of Aug 2025, 2025-Q2 (pub Aug) is out -> trailing 4 = 2024 Q3..Q4 + 2025 Q1..Q2.
        assertEquals(186.0 + 333 + 244 + 166, GoldIndexEngine.cbTonnesFromQuarterly(cbQ, 2025, 8)!!, 1e-6)
    }

    @Test fun cb_quarterly_falls_back_when_sparse() {
        assertNull(GoldIndexEngine.cbTonnesFromQuarterly(emptyList(), 2025, 6))           // no feed
        assertNull(GoldIndexEngine.cbTonnesFromQuarterly(cbQ.take(3), 2025, 6))           // < 4 published
        // Before any quarter has published, also fall back (Jan 2024: nothing out yet).
        assertNull(GoldIndexEngine.cbTonnesFromQuarterly(cbQ, 2024, 1))
    }

    @Test fun compute_uses_quarterly_feed_when_present() {
        val dates = dailyDates(80)
        val gld = candles(dates) { 100.0 + it }
        // Feed through 2026-Q1 (published by May 2026) so >=4 quarters are live as of the test run.
        val feed = cbQ + listOf(
            CbQuarter(2025, 3, 220.0), CbQuarter(2025, 4, 310.0), CbQuarter(2026, 1, 250.0),
        )
        val report = GoldIndexEngine.compute(
            GoldIndexEngine.Inputs(gldCandles = gld, dxyCandles = emptyList(),
                realYield = emptyList(), inflation = emptyList(), cbQuarterly = feed)
        )
        val cb = report.components.first { it.name == "Central Bank Demand" }
        assertTrue("CB detail should show a live quarter (…-Qn), was '${cb.detail}'", cb.detail.contains("-Q"))
    }

    // ── Forward Signal v3: price trend + Fed cycle + real-yield direction and level ─────────
    // Weights 0.55/0.20/0.15/0.10 on fixed anchor maps (research/FORWARD_V3_2026-12-25.md has the
    // backtest that set them). These tests pin the exact anchor arithmetic.

    private fun fwdInputs(
        gldClose: (Int) -> Double = { 100.0 },
        ry: List<FredObs> = emptyList(),
        dgs2: List<FredObs> = emptyList(),
        nDays: Int = 300,
    ): GoldIndexEngine.Inputs {
        val dates = dailyDates(nDays)
        return GoldIndexEngine.Inputs(
            gldCandles = candles(dates, gldClose), dxyCandles = emptyList(),
            realYield = ry, inflation = emptyList(), dgs2 = dgs2,
        )
    }

    private fun fwdComp(r: GoldIndexEngine.Inputs, name: String) =
        GoldIndexEngine.compute(r).forwardComponents.first { it.name == name }

    @Test fun forward_priceTrend_averages_three_reads() {
        // Flat: 12M return 0 -> 45, on the 200-day average -> 47, at the 1-year high -> 80.
        assertEquals(172f / 3, fwdComp(fwdInputs(), "Price Trend").score, 0.01f)
        // 100, then 50 closes at 80: -20% -> 20; 80 vs an average of 95 -> 12; -20% from the high -> 22.
        val drop = fwdInputs(gldClose = { if (it >= 250) 80.0 else 100.0 })
        assertEquals(18f, fwdComp(drop, "Price Trend").score, 0.01f)
        assertEquals("BEARISH", fwdComp(drop, "Price Trend").label)
        // It reads the 50-day average price, so one bad day hardly moves it.
        assertTrue(fwdComp(fwdInputs(gldClose = { if (it == 299) 80.0 else 100.0 }), "Price Trend").score > 56f)
        assertFalse(fwdComp(fwdInputs(nDays = 252), "Price Trend").available)
    }

    @Test fun forward_priceTrend_ignores_highs_older_than_a_year() {
        // A 200 spike 253 closes back is outside both the 252-close high and the 200-day average;
        // it is not the 12M base either (closes[size-253] is one session later).
        val oldSpike = fwdInputs(gldClose = { if (it == 46) 200.0 else 100.0 })
        assertEquals(172f / 3, fwdComp(oldSpike, "Price Trend").score, 0.01f)
    }

    @Test fun forward_fedCycle_scores_2y_delta() {
        val dates = dailyDates(100)
        // last - vals[size-63]: first 38 obs at 5.0, rest at 4.0 -> delta -1.0 -> 75 (easing).
        assertEquals(75f, fwdComp(fwdInputs(dgs2 = obs(dates) { if (it < 38) 5.0 else 4.0 }), "Fed Cycle (2Y)").score, 0.01f)
        assertEquals(35f, fwdComp(fwdInputs(dgs2 = obs(dates) { if (it < 38) 4.0 else 5.0 }), "Fed Cycle (2Y)").score, 0.01f)
        // flat: the map is asymmetric around zero -> 55 (mild bullish tilt on hold)
        assertEquals(55f, fwdComp(fwdInputs(dgs2 = obs(dates) { 4.0 }), "Fed Cycle (2Y)").score, 0.01f)
    }

    @Test fun forward_realYield_direction_rising_is_bearish() {
        val dates = dailyDates(200)
        // last - vals[size-127]: 74 obs at the old level, so the base sits on its last one (index 73).
        fun step(from: Double, to: Double) = fwdInputs(ry = obs(dates) { if (it < 74) from else to })
        assertEquals(28f, fwdComp(step(2.00, 2.75), "Real-Yield Direction").score, 0.01f)
        assertEquals(75f, fwdComp(step(2.75, 2.00), "Real-Yield Direction").score, 0.01f)
        assertEquals(52f, fwdComp(step(2.00, 2.00), "Real-Yield Direction").score, 0.01f)
        // 6 months of history is the minimum.
        assertFalse(fwdComp(fwdInputs(ry = obs(dailyDates(126)) { 2.0 }), "Real-Yield Direction").available)
    }

    @Test fun forward_realYield_level_high_is_bullish() {
        val dates = dailyDates(600)
        fun level(v: Double) = fwdComp(fwdInputs(ry = obs(dates) { v }), "Real-Yield Level").score
        assertEquals(86f, level(2.5), 0.01f)   // the same however long the history: no percentile any more
        assertEquals(32f, level(0.0), 0.01f)
        assertEquals(12f, level(-2.0), 0.01f)
        assertEquals(92f, level(3.5), 0.01f)
        assertEquals(80f, level(2.25), 0.01f)  // midpoint of 74 and 86
    }

    @Test fun forward_composite_weights_and_renormalization() {
        val dates = dailyDates(300)
        val ry = obs(dates) { 2.25 }       // level 80, direction flat 52
        val dgs2 = obs(dates) { 4.0 }      // 55
        val trend = 172f / 3
        val full = GoldIndexEngine.compute(fwdInputs(ry = ry, dgs2 = dgs2))
        assertEquals(4, full.forwardComponents.size)
        assertEquals(0.55f * trend + 0.20f * 55f + 0.15f * 52f + 0.10f * 80f, full.forwardScore, 0.05f)
        // no DGS2 -> renormalize over 0.80
        val noFed = GoldIndexEngine.compute(fwdInputs(ry = ry))
        assertEquals((0.55f * trend + 0.15f * 52f + 0.10f * 80f) / 0.80f, noFed.forwardScore, 0.05f)
        // no FRED at all -> trend only, and the three yield components say why
        val noFred = GoldIndexEngine.compute(fwdInputs())
        assertEquals(trend, noFred.forwardScore, 0.05f)
        assertEquals(3, noFred.forwardComponents.count { !it.available && it.keyRequired })
    }

    @Test fun forward_label_follows_the_whole_number_on_screen() {
        assertEquals("BULLISH", GoldIndexEngine.toForwardLabel(59.6f))   // shown as 60
        assertEquals("NEUTRAL", GoldIndexEngine.toForwardLabel(59.4f))
        assertEquals("NEUTRAL", GoldIndexEngine.toForwardLabel(44.6f))   // shown as 45
        assertEquals("BEARISH", GoldIndexEngine.toForwardLabel(44.4f))
    }

    @Test fun forward_outlook_turns_the_score_into_odds_and_a_range() {
        // Alternating +1% / -1% log returns: every return squared is 0.0001, so both volatility reads
        // are exactly 1% a day and sigma over 63 days is sqrt(63)%. Ends on a -1% day at 100.
        val e = Math.exp(0.01)
        val r = GoldIndexEngine.compute(fwdInputs(gldClose = { if (it % 2 == 0) 100.0 * e else 100.0 }))
        val o = r.forwardOutlook!!
        val logit = 0.148 + 0.168 * (r.forwardScore - 50.0) / 10.0
        val sigma = Math.sqrt(63.0) * 0.01
        assertEquals(Math.round(100 / (1 + Math.exp(-logit))).toInt(), o.upPct)
        assertEquals(100 * Math.exp(0.625 * logit * sigma - 1.25 * sigma), o.low, 1e-6)
        assertEquals(100 * Math.exp(0.625 * logit * sigma + 1.25 * sigma), o.high, 1e-6)
        assertTrue(o.text, o.text.contains("${o.upPct}% chance of a higher GLD price"))
        // No odds without a year of prices.
        assertNull(GoldIndexEngine.compute(fwdInputs(nDays = 252)).forwardOutlook)
    }

    // ── P1-2: "needs a key" is flagged distinctly from a data/network failure ──
    @Test fun missing_fred_is_keyRequired_but_dxy_is_not() {
        val dates = dailyDates(80)
        val gld = candles(dates) { 100.0 + it }
        val dxy = candles(dates) { 100.0 + 3.0 * Math.sin(it / 10.0) }
        val report = GoldIndexEngine.compute(
            GoldIndexEngine.Inputs(gldCandles = gld, dxyCandles = dxy, realYield = emptyList(), inflation = emptyList())
        )
        fun comp(n: String) = report.components.first { it.name == n }
        // No FRED data -> unavailable *because a key is required*.
        assertFalse(comp("Real Yield Pressure").available)
        assertTrue(comp("Real Yield Pressure").keyRequired)
        assertFalse(comp("Inflation Expectations").available)
        assertTrue(comp("Inflation Expectations").keyRequired)
        // DXY is present and needs no key -> available, and never key-flagged.
        assertTrue(comp("USD Strength").available)
        assertFalse(comp("USD Strength").keyRequired)
    }
}
