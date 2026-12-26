#!/usr/bin/env python3
"""Tests Forward Signal v3 on 1976-2026 and prints the numbers quoted in research/FORWARD_V3_2026-12-25.md.

The formula, odds and ranges are imported from the live engine (aws/brief-feed/gb.py), not copied. A row holds only
what was known that evening: yields enter one observation late, and CPI on the 15th of the month after.

Inputs, in research/cache/forward-v3-2026-12/ (not in git):
  gld.csv            GLD daily, Yahoo chart API            lbma_gold_pm.json  LBMA PM fix since 1968
  dfii10.csv         10-year real yield, FRED              dgs2.csv, dgs10.csv  2- and 10-year yields, FRED
  cpi.csv            CPI-U, not seasonally adjusted, BLS   dxy.csv          US dollar index, Yahoo chart API
  t10yie.csv         10-year breakeven inflation, FRED

  python3 research/scripts/forward-v3-2026-12/evaluate.py
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

RESEARCH = Path(__file__).resolve().parents[2]
CACHE = RESEARCH / "cache" / "forward-v3-2026-12"
sys.path[:0] = [str(RESEARCH.parent / "aws" / "brief-feed"), str(RESEARCH / "scripts")]
sys.dont_write_bytecode = True
import engine_replica as app_v2
import gb

ERAS = (("1976", "1984"), ("1985", "1994"), ("1995", "2004"), ("2005", "2012"), ("2013", "2019"), ("2020", "2026"))
HALVES = (("1976", "2004"), ("2005", "2026"))
ALL = ("1976", "2026")


# -- data ------------------------------------------------------------------------------------------------

def column(name, value):
    d = pd.read_csv(CACHE / name)
    return pd.Series(pd.to_numeric(d[value], errors="coerce").values, pd.to_datetime(d[d.columns[0]])).dropna()


def known(s, days):
    """[s] as it stood on each of [days]."""
    s = s.dropna().sort_index()
    return s.reindex(s.index.union(days)).ffill().reindex(days)


def curve(s, points):
    return pd.Series(np.interp(s, *zip(*points)), s.index).where(s.notna())


def trend(c, days):
    """The trend part, read from the average of the last [days] closes. The engine uses 50."""
    x = c.rolling(days).mean()
    return (curve((x / c.shift(252) - 1) * 100, gb.ROC_12M) + curve((x / c.rolling(200).mean() - 1) * 100, gb.VS_200D)
            + curve((x / c.rolling(252).max() - 1) * 100, gb.VS_HIGH)) / 3


def panel():
    gld, y2, tips, y10 = column("gld.csv", "close"), column("dgs2.csv", "value"), column("dfii10.csv", "value"), column("dgs10.csv", "DGS10")
    fix = pd.Series({pd.Timestamp(x["d"]): x["v"][0] for x in json.load(open(CACHE / "lbma_gold_pm.json")) if x["v"][0]}).sort_index()
    ratio = (fix.reindex(gld.index) / gld).dropna().iloc[:60].median()
    p = pd.DataFrame({"c": pd.concat([fix[fix.index < gld.index[0]], gld * ratio])})
    cpi = pd.read_csv(CACHE / "cpi.csv")
    cpi = pd.Series(cpi.cpi.values, pd.to_datetime(cpi.ym + "-01")).asfreq("MS").interpolate()
    inflation = (cpi / cpi.shift(12) - 1) * 100
    inflation.index = [d + pd.DateOffset(months=1, days=14) for d in inflation.index]
    proxy = (y10 - known(inflation, y10.index)).dropna()   # the real yield before GLD and TIPS: 10-year minus trailing CPI
    modern = p.index >= gld.index[0]
    late = lambda s: known(s.shift(1), p.index)
    pick = lambda f: late(f(proxy)).where(~modern, late(f(tips)))
    p["trend"] = trend(p.c, 50)
    p["fed"] = curve(late(y2 - y2.shift(62)), gb.FED)
    p["direction"] = curve(pick(lambda s: s - s.shift(126)), gb.RY_DIRECTION)
    p["level"] = curve(pick(lambda s: s), gb.RY_LEVEL)
    p["v3"] = .55 * p.trend + .20 * p.fed + .15 * p.direction + .10 * p.level
    rank = pick(lambda s: s.rolling(1260, min_periods=504).apply(lambda x: (x < x[-1]).mean(), raw=True) * 100).clip(5, 95)
    p["v2_level"] = (.5 * p.level + .5 * rank).fillna(p.level)
    p["v2"] = .55 * p.v2_level + .25 * curve((p.c / p.c.shift(252) - 1) * 100, app_v2.TREND_ANCHORS) + .20 * p.fed
    r2 = np.log(p.c).diff() ** 2
    p["fast"], p["slow"] = r2.ewm(alpha=.03, adjust=False).mean(), r2.rolling(252).mean()
    up, down = [(s * p.c.diff()).clip(lower=0).ewm(alpha=.5, adjust=False).mean() for s in (1, -1)]
    p["rsi2"], p["above"] = 100 * up / (up + down), p.c > p.c.rolling(200).mean()
    for h in (1, 5, 20, 63, 126):
        p[f"f{h}"] = (p.c.shift(-h) / p.c - 1) * 100
    return p, gld, ratio


# -- measures ----------------------------------------------------------------------------------------------

def corr(a, b):
    return np.corrcoef(pd.Series(a).rank(), pd.Series(b).rank())[0, 1]


def monthly(p, cols, h, era):
    """Every 21st session, so that the sample isn't 21 copies of the same month."""
    return p.loc[era[0]:era[1], [*cols, f"f{h}"]].dropna().iloc[::21]


def ic(p, col, h, era):
    d = monthly(p, [col], h, era)
    return corr(d[col], d[f"f{h}"])


def compare(p, a, b, h, era, rng):
    """The IC of [a] and its lead over [b], with 95% intervals from blocks of 12 samples, about a year each."""
    d = monthly(p, [a, b], h, era).to_numpy()
    n, out = len(d), []
    for _ in range(1500):
        x = d[(rng.integers(0, n - 12, -(-n // 12))[:, None] + np.arange(12)).ravel()[:n]]
        i, j = corr(x[:, 0], x[:, 2]), corr(x[:, 1], x[:, 2])
        out.append((i, i - j))
    (a0, a1), (b0, b1) = np.percentile(out, [2.5, 97.5], axis=0).T
    i, j = corr(d[:, 0], d[:, 2]), corr(d[:, 1], d[:, 2])
    return [n, f"{i:+.2f} [{a0:+.2f}, {a1:+.2f}]", f"{i - j:+.2f} [{b0:+.2f}, {b1:+.2f}]"]


def table(title, head, rows):
    print(f"\n{title}\n" + pd.DataFrame(rows, columns=head).to_string(index=False))


def main():
    p, gld, ratio = panel()
    rng = np.random.default_rng(3)
    have = p.v3.dropna()
    print(f"score from {have.index[0].date()} to {have.index[-1].date()}, {len(have)} days; newest {have.iloc[-1]:.1f} {gb.label(have.iloc[-1])}")

    names = ["-".join(e) for e in (*ERAS, *HALVES)]
    p["trend_fed"] = .6 * p.trend + .4 * p.fed
    table("1. RANK CORRELATION of each score with the later return (monthly samples)", ["next", "score", *names],
          [[f"{h}d", s, *(f"{ic(p, s, h, e):+.2f}" for e in (*ERAS, *HALVES))]
           for h in (20, 63, 126) for s in ("v2", "v3", "trend_fed", "trend", "fed", "direction", "level")])

    four, weights, cells = ["trend", "fed", "direction", "level"], rng.dirichlet([1] * 4, 1500), []
    for h in (63, 126):
        for era in HALVES:
            d = monthly(p, four, h, era)
            cells.append([corr(s, d[f"f{h}"]) for s in (d[four].to_numpy() @ weights.T).T])
    print(f"\n2. WEIGHTS: {100 * (np.array(cells) > 0).all(axis=0).mean():.0f}% of 1,500 random weightings of the four parts are positive at 63 and 126 days in both halves")

    table("3. UNCERTAINTY: 95% intervals, block bootstrap", ["next", "years", "samples", "v3", "v3 minus v2"],
          [[f"{h}d", "-".join(era), *compare(p, "v3", "v2", h, era, rng)] for h in (63, 126) for era in (*HALVES, ALL)])

    rows = []
    for name, cuts in (("v3", (44.5, 59.5)), ("v2", (45, 70))):   # v3's label follows the rounded score
        for era in (*HALVES, ALL):
            d = p.loc[era[0]:era[1]].dropna(subset=[name])
            row = [name, "-".join(era)]
            for mask in (d[name] < cuts[0], (d[name] >= cuts[0]) & (d[name] < cuts[1]), d[name] >= cuts[1]):
                row += [f"{100 * mask.mean():.0f}%"] + [f"{r.mean():+.2f}% / {100 * (r > 0).mean():.0f}%" for r in (d.f63[mask].dropna(), d.f126[mask].dropna())]
            rows.append(row)
    table("4. LABELS: share of days, then mean return / share of rises over 63 and 126 days",
          ["score", "years", *(f"{w} {x}" for w in ("BEARISH", "NEUTRAL", "BULLISH") for x in ("days", "63d", "126d"))], rows)

    table("5. NORMAL ODDS: how often gold was higher later, %", ["next", "1973-2026", "1973-2004", "2005-2026"],
          [[f"{h}d", *(f"{100 * (r[r != 0] > 0).mean():.1f}" for a, b in (("1973", "2026"), ("1973", "2004"), ("2005", "2026")) for r in [p[f'f{h}'][a:b].dropna()])] for h in (1, 5, 20, 63)])

    # Odds. Walk-forward: refit every 63 days on what was known, keep half the slope, compare with the running base rate.
    def fit(x, y):
        a, b = np.c_[np.ones(len(x)), x], np.zeros(2)
        for _ in range(30):
            q = 1 / (1 + np.exp(-a @ b))
            step = np.linalg.solve((a * (q * (1 - q))[:, None]).T @ a + np.diag([1e-6, 5]), a.T @ (y - q) - np.array([1e-6, 5]) * b)
            b += step
            if abs(step).max() < 1e-8:
                break
        return b
    rows = []
    for h in (5, 20, 63):
        d = p[["v3", f"f{h}"]].dropna()
        x, y, start = ((d.v3 - 50) / 10).to_numpy(), (d[f"f{h}"] > 0).to_numpy(float), d.index.searchsorted(pd.Timestamp("1985-01-01"))
        q, base = np.full(len(d), np.nan), np.full(len(d), np.nan)
        for i in range(start, len(d), 63):
            seen = i - h
            a, b = fit(x[:seen:5], y[:seen:5])
            q[i:i + 63], base[i:i + 63] = 1 / (1 + np.exp(-(a + b * x[:seen].mean() / 2 + b / 2 * x[i:i + 63]))), y[:seen].mean()
        z = pd.DataFrame({"q": (q - y) ** 2, "b": (base - y) ** 2}, d.index).dropna()
        skill = lambda s: f"{100 * (1 - s.q.mean() / s.b.mean()):+.2f}%"
        rows.append([f"{h}d", skill(z), skill(z[:"2004"]), skill(z["2005":]), skill(z["2026":])])
        a, b = fit(x[::5], y[::5])
        print(f"{'' if rows[1:] else chr(10)}    odds constants for {h} days, fitted on all years: ({a + b * x.mean() / 2:.3f}, {b / 2:.3f}); the engine has {gb.ODDS[h]}")
    table("6. ODDS, walk-forward since 1985: squared-error improvement on the running base rate", ["next", "all", "1985-2004", "2005-2026", "2026"], rows)

    rows = []
    for h in gb.HORIZONS:
        w, k50, k80 = gb.SPREAD[h]
        sigma = np.sqrt(h * (w * p.fast + (1 - w) * p.slow))
        if h == 1:
            odds = pd.Series(np.select([p.above & (p.rsi2 < 40), ~p.above & (p.rsi2 > 85)], [.55, .46], .51), p.index)
            logit = np.log(odds / (1 - odds))
        else:
            logit = gb.ODDS[h][0] + gb.ODDS[h][1] * (p.v3 - 50) / 10
        miss = ((np.log(p.c.shift(-h) / p.c) / sigma) - .625 * logit).where(p.v3.notna()).dropna().abs()
        rows.append([f"{h}d", f"{100 * (miss <= k50).mean():.0f}%", f"{100 * (miss <= k80).mean():.0f}%", *(f"{100 * (miss[a:b] <= k80).mean():.0f}%" for a, b in (*ERAS, ("2026", "2026")))])
    table("7. RANGES: how often the close landed inside", ["next", "50% range", "80% range", *("-".join(e) for e in ERAS), "2026"], rows)

    rows = []
    for name, m in (("dip in an uptrend (above the 200-day average, RSI2 < 40)", p.above & (p.rsi2 < 40)), ("spike in a downtrend (below it, RSI2 > 85)", ~p.above & (p.rsi2 > 85))):
        rows.append([name, *(f"{100 * (r[r != 0] > 0).mean():.0f}% of {len(r)}" for a, b in (("1975", "2004"), ("2005", "2015"), ("2016", "2026")) for r in [p.f1[m][a:b].dropna()])])
    table("8. NEXT SESSION: share of rises", ["state", "1975-2004", "2005-2015", "2016-2026"], rows)

    now = p["2026":].dropna(subset=["v3"])
    marks = now.v3.map(gb.label)
    price = now.c / ratio
    print("\n9. 2026: v3 labels", marks.value_counts().to_dict(), "; changes:", "; ".join(f"{d:%b %-d} {marks[d]} (GLD {price[d]:.2f})" for d in marks.index[marks != marks.shift()]))
    top = price.idxmax()
    print(f"   highest close {price[top]:.2f} on {top:%b %-d}, when v3 was {now.v3[top]:.0f} and v2 {now.v2[top]:.0f}")
    live = p["2026-07-03":].dropna(subset=["f63"])
    print(f"   v2 since its release on July 3: {len(live)} days with a known 63-day result, BULLISH (70+) on {100 * (live.v2 >= 70).mean():.0f}% of them; "
          f"mean result {live.f63.mean():+.1f}%, {100 * (live.f63 > 0).mean():.0f}% higher. v3 on those days: {live.v3.map(gb.label).value_counts().to_dict()}")
    print(f"   v3 against the past 5 days' return in 2026: {corr(now.v3, (p.c / p.c.shift(5) - 1).reindex(now.index)):+.2f}; mean daily change {now.v3.diff().abs().mean():.1f} points")

    # The app's Gold Index, rebuilt from the same files. Does a HOT reading say anything about what comes next?
    app_v2.INPUTS = CACHE
    spot = app_v2.spot_series(app_v2.load_inputs()).set_index("date").composite
    d = p[["v3", "f63"]].join(spot.set_axis(pd.to_datetime(spot.index)).rename("spot"), how="inner").dropna()
    hot, marks = d.spot >= 70, d.v3.map(gb.label)
    rises = lambda mask: f"{100 * (d.f63[mask] > 0).mean():.0f}% of {mask.sum()}"
    table("10. GOLD INDEX AT 70+ (HOT): share of rises over the next 63 days since 2005", ["v3 label", "HOT days", "other days"],
          [[name, rises(mask & hot), rises(mask & ~hot)] for name, mask in (("any", marks != ""), *((x, marks == x) for x in ("BULLISH", "NEUTRAL", "BEARISH")))])
    f, m, n, gaps = d.f63.to_numpy(), hot.to_numpy(), len(d), []
    for _ in range(1500):   # blocks of 126 days
        i = (rng.integers(0, n - 126, -(-n // 126))[:, None] + np.arange(126)).ravel()[:n]
        gaps.append(f[i][m[i]].mean() - f[i][~m[i]].mean() if m[i].any() else np.nan)
    low, high = np.nanpercentile(gaps, [2.5, 97.5])
    days = [100 * (d.f63[k::21][hot[k::21]] > 0).mean() for k in range(21)]
    print(f"    all days {100 * (f > 0).mean():.0f}%; HOT days sampled monthly {min(days):.0f}-{max(days):.0f}%, by starting day; "
          f"mean return {f[m].mean():+.1f}% after HOT, {f[~m].mean():+.1f}% after other days, difference {f[m].mean() - f[~m].mean():+.1f} points [{low:+.1f}, {high:+.1f}]")

    # Why the trend is read from the 50-day average price and not from the last close.
    rows, week = [], p.c / p.c.shift(5) - 1
    for n in (1, 10, 20, 50, 100):
        p[f"avg{n}"] = s = p.v3 + .55 * (trend(p.c, n) - p.trend)
        marks = s.dropna().map(gb.label)
        each = [np.mean([corr(d[k::21, 0], d[k::21, 1]) for k in range(21)]) for a, b in (*ERAS, ALL) for d in [p.loc[a:b, [f"avg{n}", "f63"]].dropna().to_numpy()]]
        rows.append([n, *(f"{x:+.2f}" for x in each), f"{(marks != marks.shift()).iloc[1:].sum() / (len(marks) / 252):.0f}", f"{s.diff().abs().mean():.2f}", f"{corr(*pd.concat([s, week], axis=1).dropna().to_numpy().T):+.2f}"])
    table("11. DAYS AVERAGED for the trend: 63-day IC (mean of 21 sampling days), label changes a year, daily change, IC with the past 5 days",
          ["closes", *("-".join(e) for e in (*ERAS, ALL)), "changes", "daily", "past 5d"], rows)
    table("    50 closes against the last close", ["next", "years", "samples", "50 closes", "gain over the last close"],
          [[f"{h}d", "-".join(era), *compare(p, "v3", "avg1", h, era, rng)] for h in (20, 63, 126) for era in (*HALVES, ALL)])


if __name__ == "__main__":
    main()
