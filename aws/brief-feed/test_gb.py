"""Tests for gb.py: python3 aws/brief-feed/test_gb.py"""
import binascii, io, json, math, os, re, sys, tempfile, unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
KOTLIN = os.path.join(HERE, "../../shared/src/commonMain/kotlin/com/sun/aurum/domain/gold/GoldIndexEngine.kt")
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import gb


class GbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        gb.D, gb.RAW, gb.ARGS = f"{self.tmp.name}/d", f"{self.tmp.name}/raw", []
        os.makedirs(gb.D), os.makedirs(gb.RAW)

    def tearDown(self):
        self.tmp.cleanup()

    def page(self, name, text):
        open(f"{gb.RAW}/{name}", "w").write(text)
        return f"{gb.RAW}/{name}"

    def history(self, last=date(2026, 12, 23), n=300, close=lambda i: 100 + math.sin(i / 9)):
        """n sessions of prices and yields ending on `last`."""
        days, d = [], last
        while len(days) < n:
            days.append(d.isoformat())
            d = gb.shift(d, -1)
        days.reverse()
        gb.write_hist(gb.D, {x: dict(open=close(i), high=close(i) + 1, low=close(i) - 1, close=close(i)) for i, x in enumerate(days)})
        gb.write_tab("fred", {x: dict(DFII10=2.0, T10YIE=2.0, DGS2=4.0, DGS10=4.0) for x in days})
        gb.save("plan.json", dict(last_session=last.isoformat(), edition="evening", now_et=f"{last}T18:04"))
        return days

    def test_calendar(self):
        closed = {2026: "01-01 01-19 02-16 04-03 05-25 06-19 07-03 09-07 11-26 12-25",
                  2027: "01-01 01-18 02-15 03-26 05-31 06-18 07-05 09-06 11-25 12-24",
                  2028: "01-17 02-21 04-14 05-29 06-19 07-04 09-04 11-23 12-25"}
        for year, days in closed.items():
            self.assertEqual(days, " ".join(sorted(d.strftime("%m-%d") for d in gb.holidays(year))))
        self.assertEqual(date(2026, 12, 28), gb.shift(date(2026, 12, 24), 1))
        self.assertEqual(date(2026, 11, 25), gb.shift(date(2026, 11, 27), -1))
        self.assertEqual(9, gb.eastern(datetime(2026, 12, 26, 14, 5)).hour)
        self.assertEqual(18, gb.eastern(datetime(2026, 7, 1, 22, 5)).hour)

    def test_formula_matches_the_app(self):
        src = open(KOTLIN).read()
        def anchors(name):
            body = re.search(rf"{name} = listOf\((.*?)\n    \)", src, re.S)[1]
            return tuple((float(a), float(b)) for a, b in re.findall(r"(-?[\d.]+) to ([\d.]+)f", body))
        const = lambda name: float(re.search(rf"const val {name}\s*=\s*([\d.]+)", src)[1])
        for kt, py in (("ROC_12M_ANCHORS", gb.ROC_12M), ("VS_200D_ANCHORS", gb.VS_200D), ("VS_HIGH_ANCHORS", gb.VS_HIGH), ("FED_ANCHORS", gb.FED),
                       ("RY_DIRECTION_ANCHORS", gb.RY_DIRECTION), ("RY_LEVEL_ANCHORS", gb.RY_LEVEL)):
            self.assertEqual(anchors(kt), py, kt)
        weights = [w for _, w, _, _ in gb.parts([100.0] * 253, [4.0] * 63, [2.0] * 127)]
        self.assertEqual([const(f"W_FWD_{x}") for x in ("TREND", "FED", "RY_DIR", "RY_LEVEL")], weights)
        self.assertEqual((const("ODDS_INTERCEPT"), const("ODDS_SLOPE")), gb.ODDS[63])
        self.assertEqual(const("RANGE_80"), gb.SPREAD[63][2])

    def test_score_parts(self):
        flat = gb.parts([100.0] * 253, [5.0] + [4.0] * 62, [2.0] + [2.75] * 126)
        self.assertAlmostEqual(172 / 3, flat[0][2])  # the same cases as GoldIndexEngineTest
        self.assertAlmostEqual(75, flat[1][2])
        self.assertAlmostEqual(28, flat[2][2])
        trend = lambda closes: gb.parts(closes, [4.0] * 63, [2.0] * 127)[0][2]
        self.assertAlmostEqual(18, trend([100.0] * 203 + [80.0] * 50))
        self.assertGreater(trend([100.0] * 252 + [80.0]), 56)  # one day hardly moves it
        self.assertEqual(["BEARISH", "NEUTRAL", "NEUTRAL", "BULLISH"], [gb.label(x) for x in (44.4, 44.6, 59.4, 59.6)])

    def test_next_session_odds_follow_the_tested_states(self):
        up, down = [100 + i / 10 for i in range(253)], [200 - i / 10 for i in range(253)]
        self.assertAlmostEqual(.51, gb.odds(1, 50, up))
        self.assertAlmostEqual(.55, gb.odds(1, 50, up + [120, 119, 118]))    # dip in an uptrend
        self.assertAlmostEqual(.46, gb.odds(1, 50, down + [176, 177, 178]))  # spike in a downtrend

    def test_price_page_layouts(self):
        want = {"2026-12-23": dict(open=3600.1, high=3610, low=3590, close=3605.5)}
        for text in ("| Dec 23, 2026 | 3,600.10 | 3,610.00 | 3,590.00 | 3,605.50 | 3,605.50 | 89,293 |", "Dec 23, 2026\t3,600.10\t3,610.00\t3,590.00\t3,605.50\t3,605.50\t89,293",
                     "2026-12-23,3600.10,3610,3590,3605.5,3605.5,89293"):
            self.assertEqual(want, gb.price_rows("Date Open\n" + text))
        for text in ("The page has 10 rows from 2026-12-11 to 2026-12-24.", "- 12-24: 332.44", "Dec 24, 2026: 332.44, up 0.34%",
                     "[WebFetch note: retrieved_at: 2026-12-24 22:43 UTC (stored copy)]", "2026-12-24 to 2026-12-28 was a holiday week"):
            self.assertEqual({}, gb.price_rows(text), text)

    def test_a_price_row_that_cannot_be_right_is_left_out(self):
        rows = {24: "101 | 102 | 100 | 101.5 | 101.5 | 9", 23: "100 | 101 | 99 | 100.5 | 100.5 | 9", 22: "99 | 100 | 98 | 99.5 | 99.5 | 9"}
        def left_out(*extra, **change):
            page = [*{**rows, **{int(k[1:]): v for k, v in change.items()}}.items(), *extra]
            self.page("yahoo_dxy.txt", "\n".join(f"Dec {day}, 2026 | {row}" for day, row in page))
            data, why = gb.read_page("yahoo_dxy.txt", "2026-12-24")
            missing = [d for d in rows if f"2026-12-{d}" not in data]
            self.assertTrue(not missing or "can't be right" in why)  # nothing is left out silently
            return missing, why
        self.assertEqual(([], None), left_out())
        self.assertEqual(([], None), left_out(d24="101 | 102 | 100 | 101.5 | -"))       # no second close to compare
        self.assertEqual(([], None), left_out(d24="101 | 102 | 100 | 101.5 | 89,293"))  # that is the volume
        self.assertEqual(([], None), left_out((23, rows[23])))                          # the same row twice does no harm
        self.assertEqual([24], left_out(d24="101 | 102 | 100 | 107.5 | 101.5 | 9")[0])
        self.assertEqual([24], left_out(d24="101 | 102 | 100 | 101.5 | 107.5 | 9")[0])
        self.assertEqual([24], left_out(d24="101 | 102 | 100 | 201.5 | 101.5 | 9")[0])  # not taken for a line of text
        self.assertEqual([24, 23], left_out(d24=rows[23])[0])                           # either date could be the wrong one
        self.assertEqual([23], left_out((23, "100 | 101 | 99 | 100.7 | 100.7 | 9"))[0])
        for day in (26, 28):                                                            # a Saturday, and a day still to come
            self.assertIn(f"can't be right: Dec {day}.", left_out((day, "103 | 104 | 102 | 103.5 | 103.5 | 9"))[1])

    def plan(self, now, **state):
        gb.save("state.json", state)
        gb.ARGS = ["plan", "--now", now]
        with redirect_stdout(io.StringIO()):
            gb.cmd_plan()
        return gb.load(f"{gb.D}/plan.json")

    def test_plan(self):
        self.history(date(2026, 12, 24))
        files = lambda p: " ".join(f["file"].split(".")[0] for f in p["fetch"])
        done = dict(session="2026-12-24", checks=dict(gld=dict(ok=True, asof="2026-12-24")), cftc=dict(asof="2026-12-21"))
        weekend = self.plan("2026-12-26T09:03", **done)
        self.assertEqual(("", "2026-12-24", "2026-12-28", False), (files(weekend), weekend["last_session"], weekend["next_session"], weekend["market_open_today"]))
        morning, evening = self.plan("2026-12-28T09:03", **done), self.plan("2026-12-28T18:03", **done)
        self.assertEqual("quote kitco yahoo_gc yahoo_dxy", files(morning))
        self.assertEqual("bars tsy_real tsy_nominal fred yahoo_gld yahoo_gc yahoo_dxy", files(evening))
        self.assertIn("days=6&", evening["fetch"][0]["url"])
        self.assertEqual("cftc", files(self.plan("2027-01-02T09:03", **dict(done, session="2026-12-31", checks=dict(gld=dict(ok=True, asof="2026-12-31"))))).split()[-1])
        urls = [f["url"].format(v=f["v"]) for p in (morning, evening) for f in p["fetch"]]
        self.assertEqual(len(urls), len(set(urls)))  # a stored copy of the morning's page must not serve the evening
        self.assertLess(max(map(len, urls)), 245)

    def test_a_copy_stored_before_the_close_is_not_a_close(self):
        rows = "Dec 28, 2026 | 100 | 101 | 99 | 100.5\nDec 24, 2026 | 100 | 101 | 99 | 100\n"
        for stamp, days, wrong in (("14:05", ["2026-12-24"], True), ("23:05", ["2026-12-24", "2026-12-28"], False)):
            self.page("yahoo_gc.txt", rows + f"[WebFetch note: retrieved_at: 2026-12-28 {stamp} UTC (stored copy)]")
            data, why = gb.read_page("yahoo_gc.txt", "2026-12-28")
            self.assertEqual((days, wrong), (sorted(data), bool(why)))

    def test_yields_reject_a_page_that_contradicts_stored_values(self):
        self.history(date(2026, 12, 22))
        read = lambda name, text: gb.read_page(name, self.page(name, text) and "2026-12-23")[0]
        fred = read("fred.csv", "observation_date,DFII10,T10YIE,DGS2,DGS10\n2026-12-21,2.00,2.00,4.00,4.00\n2026-12-22,2.00,2.00,4.00,4.00\n2026-12-23,,2.00,,\n")
        out = gb.do_yields(fred, read("tsy_real.csv", 'Date,"5 YR","10 YR"\n12/23/2026,3.9,4.01\n12/22/2026,3.9,4.00\n'), {}, "2026-12-23")
        self.assertTrue(any("Treasury rejected" in p for p in out["problems"]))
        self.assertNotIn("DFII10", gb.read_tab("fred")["2026-12-23"])
        real = read("tsy_real.csv", "```\nDate,10 YR\n12/23/2026,2.05\n12/22/2026,2.00\n```\n[WebFetch note: retrieved_at: 2026-12-23 22:01 UTC (stored copy)]")
        self.assertEqual([], gb.do_yields(fred, real, {}, "2026-12-23")["problems"])
        self.assertEqual(2.05, gb.read_tab("fred")["2026-12-23"]["DFII10"])
        checks = gb.load(f"{gb.D}/checks.json")
        self.assertEqual("Treasury and FRED agree to Dec 22; Dec 23 is from Treasury alone", checks["DFII10"]["note"])
        self.assertIn("FRED only", checks["DGS2"]["note"])  # the nominal page wasn't read, and its row says so
        self.assertEqual(4.0, read("tsy_nominal.csv", "Date,2 Yr,10 Yr\n12/23/2026,4.00,4.05\n")["2026-12-23"]["DGS2"])

    def test_gld_check_names_its_source(self):
        self.history(date(2026, 12, 23), close=lambda i: 300.0)
        gb.save("plan.json", dict(last_session="2026-12-24"))
        check = lambda: gb.load(f"{gb.D}/checks.json")["gld"]
        def bar(close):
            body = f"GLD,2026-12-24,300.00,302.00,299.00,{close:.2f}"
            self.page("bars.txt", f"# rows=1\nsymbol,date,open,high,low,close,check\n{body},{binascii.crc32(body.encode()) & 0xFFFF:04x}\n")
            return gb.read_page("bars.txt", "2026-12-24")[0]
        gb.do_xcheck(gb.price_rows("Dec 24, 2026 | 300.00 | 302.00 | 299.00 | 301.00 | 301.00 | 1"), "2026-12-24")  # Schwab down
        self.assertEqual((False, "Yahoo"), (check()["ok"], check()["source"]))
        gb.do_schwab(bar(301.0), "2026-12-24", {})  # Schwab back, same bar
        self.assertEqual((True, "Schwab and Yahoo agree"), (check()["ok"], check()["note"]))
        self.assertIn("differ", gb.do_schwab(bar(302.0), "2026-12-24", {})["problems"][0])
        self.assertFalse(check()["ok"])
        self.assertEqual(301.0, gb.read_hist(gb.D)["2026-12-24"]["close"])  # a dispute changes nothing by itself
        out = gb.do_schwab(bar(302.0), "2026-12-24", gb.price_rows("Dec 24, 2026 | 300.00 | 302.00 | 299.00 | 302.00 | 302.00 | 1"))
        self.assertEqual((["2026-12-24"], []), ([x["date"] for x in out["corrected"]], out["problems"]))
        self.assertEqual(302.0, gb.read_hist(gb.D)["2026-12-24"]["close"])  # two sources that agree do

    def test_futures_page(self):
        days = self.history(date(2026, 12, 23), close=lambda i: 300.0)
        gb.write_tab("gc", {d: dict(close=3300.0) for d in days[-20:-1]})
        rows = lambda **x: {days[int(k[1:]) - 10]: dict(open=v, high=v, low=v, close=v) for k, v in x.items()}  # d9 is the last day, d8 the one before
        gb.do_closes("gc", rows(d9=3306, d8=3301), days[-1])
        self.assertTrue(gb.load(f"{gb.D}/checks.json")["gc"]["ok"])
        self.assertEqual(3301, gb.read_tab("gc")[days[-2]]["close"])  # a late settlement is taken
        gb.do_closes("gc", rows(d9=3390), days[-1])
        self.assertIn("mistimed", gb.load(f"{gb.D}/checks.json")["gc"]["note"])
        for wrong in (rows(d9=2900, d8=2900), rows(d5=3310, d6=3310, d7=3310, d8=3310), rows(d9=330)):
            self.assertIn("rejected", gb.do_closes("gc", wrong, days[-1])["problems"][0])

    def test_cftc_page_checks_itself(self):
        def record(day, **change):
            r = {c: "10" for side in gb.CFTC_SIDES.values() for c in side}
            r.update(report_date_as_yyyy_mm_dd=f"{day}T00:00:00.000", open_interest_all="110", m_money_positions_long_all="40", m_money_positions_short_all="40")
            return dict(r, **change)
        good = [record("2026-12-21", m_money_positions_short_all=15, nonrept_positions_short_all=35), record("2026-12-16")]
        note = "\n[WebFetch note: retrieved_at: 2026-12-25 15:03 UTC (stored copy)]"
        self.assertEqual(("2026-12-21", 25, 25), tuple(gb.parse_cftc("Here:\n" + json.dumps(good) + note)[k] for k in ("asof", "mm_net_long", "mm_net_chg")))
        self.page("cftc.json", json.dumps([dict(good[0], m_money_positions_long_all="48"), good[1]]))
        self.assertIn("misread", gb.read_page("cftc.json", "2026-12-24")[1])

    def test_ingest_asks_once_for_a_page_that_was_not_copied(self):
        days = self.history(date(2026, 12, 23), close=lambda i: 300.0)
        gb.write_tab("dxy", {d: dict(close=100.0) for d in days})
        plan = self.plan("2026-12-28T09:03", session="2026-12-24", checks=dict(gld=dict(ok=True, asof="2026-12-24")),
                         cftc=dict(asof="2026-12-21", mm_net_long=1, mm_net_chg=1, reconciled=True))
        gb.write_hist(gb.D, dict(gb.read_hist(gb.D), **{"2026-12-24": dict(open=300, high=301, low=299, close=300)}))
        self.page("quote.csv", "I can't return the file verbatim, but the last price is 303.00.")
        self.page("kitco.txt", "Bid 3,300")
        self.page("yahoo_dxy.txt", "Dec 28, 2026 | 101 | 101 | 101 | 101 | 101 | -\nDec 24, 2026 | 100 | 100 | 100 | 100 | 100 | -")
        def ingest():
            out = io.StringIO()
            with redirect_stdout(out), self.assertRaises(SystemExit):
                gb.cmd_ingest()
            return out.getvalue()
        first = ingest()
        again = first.split("READ AGAIN")[1]
        self.assertIn(plan["fetch"][0]["url"].format(v=plan["fetch"][0]["v"] + 1), again)
        self.assertIn("yahoo_gc.txt", again)  # never saved
        self.assertNotIn("yahoo_dxy.txt", again)
        self.page("quote.csv", "symbol,last,prev_close,chg_pct,trade_time\nGLD,303.00,300.00,1.00,2026-12-28 09:01:10 -05:00")
        second = ingest()
        self.assertNotIn("READ AGAIN", second)
        self.assertIn("yahoo_gc.txt: not saved (left out)", second)
        self.assertIn("| GLD, last trade (Schwab) | $303.00 | +1.00% | 2026-12-28 09:01:10 -05:00 |", second)
        self.assertIn("| US dollar index (DXY, Yahoo) | 101.00 | +1.00% | Dec 28, unfinished |", second)

    def unpack(self, session):
        """Store the working tables as the database would hold them, then load them the way a run does."""
        src = f"{self.tmp.name}/docs"
        os.makedirs(src)
        gld, fred = open(f"{gb.D}/gld.csv").read(), open(f"{gb.D}/fred.csv").read()
        docs = [dict(source="x", md5="y"), dict(csv=gld, rows=300, asof=session), dict(fred=fred, gc="date,close\n", dxy="date,close\n"), dict(rows=[]),
                dict(facts=[], fred={}, gc=[], session=session)]
        for i, d in enumerate(docs):
            json.dump(dict(notice="data", data=d, id="x", version=i + 80), open(f"{src}/blob-{i}.txt", "w"))
        gb.ARGS = ["unpack", src]
        with redirect_stdout(io.StringIO()):
            gb.cmd_unpack()

    def test_a_corrected_page_replaces_the_mistyped_one(self):
        self.history(date(2026, 12, 22), close=lambda i: 300.0 + i / 10)
        self.unpack("2026-12-22")
        gb.ARGS = ["plan", "--now", "2026-12-23T18:04"]
        with redirect_stdout(io.StringIO()):
            gb.cmd_plan()
        body = "GLD,2026-12-23,330.00,331.00,329.00,330.50"
        yahoo = "Dec 23, 2026 | 330.00 | 331.00 | 329.00 | {} | 330.50 | 9"
        fred = "observation_date,DFII10,T10YIE,DGS2,DGS10\n2026-12-21,2.00,2.00,4.00,4.00\n2026-12-22,{},2.00,4.00,4.00\n"
        right = {"bars.txt": f"# rows=1\nsymbol,date,open,high,low,close,check\n{body},{binascii.crc32(body.encode()) & 0xFFFF:04x}\n",
                 "yahoo_gld.txt": yahoo.format("330.50"), "fred.csv": fred.format("2.00"),
                 "tsy_real.csv": "Date,7 YR,10 YR,20 YR\n12/23/2026,1.93,2.03,2.23\n12/22/2026,1.90,2.00,2.20\n",
                 "tsy_nominal.csv": "Date,2 Yr,3 Yr,7 Yr,10 Yr,20 Yr\n12/23/2026,4.02,4.02,4.03,4.04,4.44\n12/22/2026,4.00,4.00,4.00,4.00,4.40\n"}
        def ingest(**change):
            for name, text in dict(right, **{k + (".txt" if "yahoo" in k else ".csv"): v for k, v in change.items()}).items():
                self.page(name, text)
            out = io.StringIO()
            with redirect_stdout(out), self.assertRaises(SystemExit):
                gb.cmd_ingest()
            table, _, rest = out.getvalue().split("PINNED TABLE")[1].partition("PROBLEMS")
            return table, rest, open(f"{gb.D}/fred.csv").read() + open(f"{gb.D}/gld.csv").read()
        clean = ingest()
        self.assertIn("| 2.03% | +3 bp |", clean[0])
        self.assertIn("Dec 23 is from Treasury alone", clean[0])
        plan = gb.load(f"{gb.D}/plan.json")
        month_start = right["tsy_real.csv"].replace("12/22/2026,1.90,2.00,2.20\n", "")
        for page, text, sign in (("tsy_real", right["tsy_real.csv"].replace("2.03", "2.08"), "DFII10 on Dec 23 moved +5 bp apart"),  # one digit, on the newest day
                                 ("tsy_real", right["tsy_real.csv"].replace("2.03", "9.03"), "Treasury rejected"),
                                 ("tsy_real", month_start.replace("2.03", "2.23"), "DFII10 on Dec 23 moved -19 bp apart"),
                                 ("tsy_nominal", right["tsy_nominal.csv"].replace("4.02,4.02", "4.12,4.02"), "DGS2 on Dec 23 moved +10 bp apart"),
                                 ("tsy_nominal", right["tsy_nominal.csv"].replace("4.04", "4.14"), "DGS10 on Dec 23 moved +10 bp apart"),
                                 ("tsy_nominal", right["tsy_nominal.csv"].replace("12/23", "12/26"), "can't be right: Dec 26."),
                                 ("fred", fred.format("2.40"), "Treasury and FRED disagree"),
                                 ("yahoo_gld", yahoo.format("336.50"), "can't be right: Dec 23."),
                                 ("yahoo_gld", yahoo.format("336.50").replace("| 330.50 |", "| 336.50 |"), "GLD rows disagree")):
            gb.save("plan.json", plan)
            table, rest, _ = ingest(**{page: text})
            self.assertIn(sign, rest)
            self.assertIn(f"raw/{page}", rest.split("READ AGAIN")[1])
            again = ingest()
            self.assertEqual((clean[0], clean[2]), (again[0], again[2]), sign)
            self.assertNotIn("READ AGAIN", again[1].split("yahoo_gc")[-1].split("\n")[0])
        gb.save("plan.json", plan)
        table, rest, _ = ingest(tsy_real=month_start)  # nothing on the page to compare the new day with
        self.assertIn("| 2.03% | +3 bp |", table)
        self.assertNotIn("moved", rest)
        for _ in range(2):  # read twice and still there: kept, with a warning
            table, rest, _ = ingest(tsy_real=right["tsy_real.csv"].replace("2.03", "2.43"))
        self.assertIn("| 2.43% | +43 bp |", table)
        self.assertIn("⚠ an unusual move on Dec 23, seen at Treasury only", table)
        self.assertNotIn("READ AGAIN", rest)

    def test_stored_documents_are_known_by_their_fields(self):
        self.history()
        self.unpack("2026-12-23")
        self.assertEqual({"gbr_cache/gld": 81, "gbr_cache/macro": 82, "gbr_cache/forecasts": 83, "gbr_state/last": 84}, gb.load(f"{gb.D}/versions.json"))
        self.plan("2026-12-23T18:03", session="2026-12-22")
        gb.ARGS = ["call"]
        with redirect_stdout(io.StringIO()):
            gb.cmd_call()
        gb.ARGS, out, here = ["pack"], io.StringIO(), os.getcwd()
        os.chdir(self.tmp.name)
        try:
            with redirect_stdout(out):
                gb.cmd_pack()
        finally:
            os.chdir(here)
        writes = json.loads(out.getvalue())
        self.assertEqual({os.path.realpath(f"{self.tmp.name}/gb_out")}, {os.path.dirname(w["file_path"]) for w in writes})  # where the tool may read
        self.assertEqual([81, 82, 83, 84], [w["ifVersion"] for w in writes])
        self.assertEqual("2026-12-23", json.load(open(writes[3]["file_path"]))["last_call"]["session"])

    def test_one_forecast_per_session_within_limits(self):
        self.history()
        def call(*args):
            gb.ARGS = ["call", *args]
            out = io.StringIO()
            with redirect_stdout(out):
                gb.cmd_call()
            self.text = out.getvalue()
            return self.text.split()[0]
        engine = round(gb.engine("2026-12-23")["score"])
        for bad in (["--score", str(engine + 11), "--why", "a long enough reason here"], ["--score", str(engine + 5)], ["--scen", "10,50,40", "--why", "a long enough reason here"]):
            with self.assertRaises(SystemExit):
                call(*bad)
        self.assertEqual("LOGGED", call("--score", str(engine + 5), "--why", "a long enough reason here"))
        self.assertIn('"lsl": "December 23", "nsl": "December 24"', self.text)
        self.assertEqual("HELD:", call("--score", str(engine)))
        rows = gb.load(f"{gb.D}/log.json")["rows"]
        self.assertEqual((1, engine + 5), (len(rows), rows[0]["score"]))
        self.assertGreater(rows[0]["p"][3], rows[0]["pe"][3])

    def test_grades(self):
        days = self.history(close=lambda i: 100.0 + i)
        base = dict(ed="evening", made="", why="", cuts=[100, 500], scen=[25, 50, 25], out={}, r80=[[0, 1e4]] * 4)
        gb.save("log.json", dict(rows=[dict(base, s=days[-30], close=gb.read_hist(gb.D)[days[-30]]["close"], engine=50, score=55, p=[.6] * 4, pe=[.5] * 4)]))
        stats, table = gb.do_grade()
        self.assertEqual((1, 1, 1), (stats[20]["n"], stats[20]["right"], stats[20]["inside"]))
        self.assertAlmostEqual(.16, stats[20]["brief"])
        self.assertAlmostEqual(.25, stats[20]["engine"])
        self.assertNotIn(63, stats)
        self.assertIn("Too early to judge", table)
        worse = [dict(base, s=days[-60 + i], close=1e6, engine=50, score=55, p=[.6] * 4, pe=[.5] * 4) for i in range(40)]
        gb.save("log.json", dict(rows=worse))
        self.assertEqual(0, gb.tilt_limit(gb.update_outcomes()))  # 40 graded tilts that hurt switch tilting off


if __name__ == "__main__":
    unittest.main(warnings="ignore")  # gb.py is a short script: it lets the interpreter close its files
