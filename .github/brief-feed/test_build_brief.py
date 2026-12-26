"""Tests for build_brief.py: python3 .github/brief-feed/test_build_brief.py"""
import datetime as dt
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_brief as bb

NOW = dt.datetime(2026, 12, 26, 23, 45, tzinfo=dt.timezone.utc)      # a Saturday; December 25 was a holiday
ARTICLES = [{"headline": f"Headline {i}", "source": "Desk", "url": f"https://example.com/{i}", "date": "2026-12-26"} for i in range(6)]
MODEL = {"signal": "BULLISH", "score": 72, "description": "A description that is long enough to pass the check.",
         "key_factors": ["one", "two", "three"], "yesterday_recap": "A recap that is long enough to pass the eighty character minimum that validate() sets.",
         "today_outlook": "An outlook that is long enough to pass the eighty character minimum that validate() sets.",
         "news": [{"i": i, "summary": "Why this matters for gold today."} for i in range(5)]}
REPORT = {"schema": 1, "as_of_utc": "2026-12-26T23:12:00Z", "forecast": {"chance_higher_pct": {"1m": 48}},
          "brief": {"sig": "BEARISH", "score": 32, "desc": MODEL["description"], "yr": MODEL["yesterday_recap"], "to": MODEL["today_outlook"],
                    "lsl": "December 24", "nsl": "December 28", "kf": ["a", "b", "c"], "why": "Because.", "cons": "They say.", "fals": ["Soften: x"], "news": []},
          "scenarios": [{"label": "Low", "probability": 25, "trigger": "t", "target": "GLD below $316 (gold $3,470)"}]}


def reply(body):
    return io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())


def feeds(last="2026-12-24", close=lambda i: 500 - i * .8, yields_to="2026-12-24"):
    """urlopen for Yahoo's daily history and the FRED feed: 300 sessions ending on [last]."""
    def sessions(end, n):
        days = [dt.date.fromisoformat(end)]
        while len(days) < n:
            days.append(bb.gb.shift(days[-1], -1))
        return days[::-1]
    def opener(req, timeout=0):
        url = req if isinstance(req, str) else req.full_url
        if "fred_daily" in url:
            days = [d.isoformat() for d in sessions(yields_to, 200)]
            return reply({"series": {s: {"dates": days, "values": [v] * 200} for s, v in (("DGS2", 4.0), ("DFII10", 2.0))}})
        days = sessions(last, 300)
        stamps = [int(dt.datetime(d.year, d.month, d.day, 14, 30, tzinfo=dt.timezone.utc).timestamp()) for d in days]
        return reply({"chart": {"result": [{"meta": {"gmtoffset": -18000}, "timestamp": stamps, "indicators": {"quote": [{"close": [close(i) for i in range(300)]}]}}]}})
    return opener


class Test(unittest.TestCase):
    def quiet(self, f, *a, **k):
        self.log = io.StringIO()
        with redirect_stdout(self.log):
            return f(*a, **k)

    def test_sessions_skip_holidays(self):
        def at(text):
            (last, _), (nxt, _) = bb.session_dates(dt.datetime.fromisoformat(text))
            return last, nxt
        self.assertEqual(("December 24", "December 28"), at("2026-12-25T18:45"))
        self.assertEqual(("December 24", "December 28"), at("2026-12-28T09:45"))
        self.assertEqual(("December 28", "December 29"), at("2026-12-28T18:45"))
        self.assertEqual(("December 22", "December 23"), at("2026-12-23T15:59"))
        self.assertEqual(("December 23", "December 24"), at("2026-12-23T16:00"))

    def test_computed_call(self):
        with mock.patch.object(bb.urllib.request, "urlopen", feeds()):
            call = self.quiet(bb.engine_call, dt.date(2026, 12, 24))
        self.assertEqual("BEARISH", call["sig"])
        expected = bb.gb.total(bb.gb.parts([500 - i * .8 for i in range(300)], [4.0] * 200, [2.0] * 200))
        self.assertEqual(round(expected), call["score"])

    def test_no_computed_call_on_short_or_stale_data(self):
        for bad in (feeds(last="2026-12-23"), feeds(yields_to="2026-12-10"), lambda *a, **k: reply(b"<html>")):
            with mock.patch.object(bb.urllib.request, "urlopen", bad):
                self.assertIsNone(self.quiet(bb.engine_call, dt.date(2026, 12, 24)))

    def build(self, report, call):
        prompts = []
        def generate(prompt, key):
            prompts.append(prompt)
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(MODEL)}]}}]}, "test-model"
        with mock.patch.multiple(bb, fetch_quote=lambda: None, fetch_news=lambda now: ARTICLES, generate=generate, engine_call=lambda last: call,
                                 find_todays_doc=lambda folder, now: "doc" if report else None), \
             mock.patch.object(bb.urllib.request, "urlopen", lambda *a, **k: reply(("Text\n```json\n" + json.dumps(report, indent=2) + "\n```").encode())), \
             mock.patch.dict(os.environ, {"DEEP_RESEARCH_DOC_ID": ""}):
            return self.quiet(bb.build_feed, "key", NOW), prompts[0]

    def test_desk_brief_wins_across_a_holiday(self):
        feed, _ = self.build(REPORT, {"sig": "NEUTRAL", "score": 47, "basis": "price trend 40/100"})
        self.assertEqual(("deep-research", "BEARISH", 32, "Because."), (feed["analysis_source"], feed["brief"]["sig"], feed["brief"]["score"], feed["brief"]["why"]))
        self.assertEqual(5, len(feed["brief"]["news"]))

    def test_a_rejected_desk_brief_still_leaves_a_computed_score(self):
        thin = dict(REPORT, brief=dict(REPORT["brief"], yr="Too short."))
        feed, _ = self.build(thin, {"sig": "BEARISH", "score": 33, "basis": "price trend 14/100"})
        self.assertEqual(("rss", "BEARISH", 33), (feed["analysis_source"], feed["brief"]["sig"], feed["brief"]["score"]))

    def test_without_a_desk_brief_the_score_is_computed_not_chosen_by_the_model(self):
        feed, prompt = self.build(None, {"sig": "BEARISH", "score": 33, "basis": "price trend 14/100"})
        self.assertEqual(("rss", "BEARISH", 33), (feed["analysis_source"], feed["brief"]["sig"], feed["brief"]["score"]))
        self.assertIn("BEARISH, 33/100", prompt)
        feed, prompt = self.build(None, None)
        self.assertEqual(("BULLISH", 72), (feed["brief"]["sig"], feed["brief"]["score"]))
        self.assertNotIn("THE DESK'S CALL", prompt)


if __name__ == "__main__":
    unittest.main(warnings="ignore")
