#!/usr/bin/env python3
"""gb.py - Gold Brief engine (stdlib only). Code makes every number and table; the writer adds judgement.

One run, in order:
  gb.py unpack FILE_OR_DIR [...]            stored documents -> working files
  gb.py plan [--now YYYY-MM-DDTHH:MM]       edition, sessions, pages to read, stored facts
  gb.py ingest                              read every saved page, cross-check, print the pinned table,
                                            the engine's forecast and the track record
  gb.py call [--score N] [--scen A,B,C] [--why TEXT]   log the one forecast for this session
  gb.py pack [--facts FILE]                 documents to save, as a ready list of writes
Any time: gb.py pct NAME NOW PREV [...] (% changes and the gaps between them), gb.py tech, gb.py grade
Options: --data DIR (default ~/gb/d; pages are read from its sibling raw/), --asof YYYY-MM-DD (default: the
session `plan` chose), --out DIR (default gb_out in the current folder, from where the database tool may take
files). Exit code 1 means a check failed; the reason is under PROBLEMS.

The writer copies every page by hand, so a digit can be mistyped. Each page is therefore checked against itself,
the stored values and a second source, and every ingest starts again from the stored documents: a corrected page
replaces whatever the mistyped one left behind.

The score is the app's Forward Signal v3 (GoldIndexEngine.kt), number for number. Method, tests and limits:
research/FORWARD_V3_2026-12-25.md in the app's repository.
"""
import binascii, csv, io, json, math, os, re, shutil, sys
from datetime import date, datetime, timedelta, timezone

VERSION = "2.4"
METHOD = "Forward Signal v3"
ARGS = sys.argv[1:]
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def opt(name, default=None):
    return ARGS[ARGS.index(name) + 1] if name in ARGS else default


def pos():
    out, skip = [], False
    for a in ARGS[1:]:
        if skip:
            skip = False
        elif a.startswith("--"):
            skip = True
        else:
            out.append(a)
    return out


D = opt("--data", os.path.expanduser("~/gb/d"))
RAW = os.path.join(os.path.dirname(os.path.abspath(D)), "raw")


def load(path, default=None):
    try:
        doc = json.load(open(path))
    except FileNotFoundError:
        return default
    return doc.get("data", doc) if isinstance(doc, dict) else doc


def save(name, obj):
    json.dump(obj, open(f"{D}/{name}", "w"))


def target():
    """The session this run should cover."""
    return opt("--asof") or load(f"{D}/plan.json", {}).get("last_session") or max(read_hist(D))


def asof_date():
    """The session the figures are for: the target, or the newest stored one when its GLD bar can't be read."""
    return max(x for x in read_hist(D) if x <= target())


def lines(d):
    return "\n".join(f"{k}: {json.dumps(v)}" for k, v in d.items())


def count(n, thing):
    return f"{n} {thing}{'' if n == 1 else 's'}"


def note(key, asof, ok, text, source=None):
    """Remember a cross-check's result for the pinned table (and for the next edition)."""
    checks = load(f"{D}/checks.json", {})
    checks[key] = dict(asof=asof, ok=ok, note=text, **({"source": source} if source else {}))
    save("checks.json", checks)


# -- calendar ---------------------------------------------------------------------------------------

def eastern(utc):
    def sunday(month, first):
        d = date(utc.year, month, first)
        return d + timedelta((6 - d.weekday()) % 7)
    start, end = sunday(3, 8), sunday(11, 1)
    dst = datetime(start.year, 3, start.day, 7) <= utc < datetime(end.year, 11, end.day, 6)
    return utc - timedelta(hours=4 if dst else 5)


def holidays(y):
    """NYSE full-day closures by rule. One-off closures (a day of mourning) are not predictable."""
    def nth(month, weekday, n):
        d = date(y, month, 1)
        return d + timedelta((weekday - d.weekday()) % 7 + 7 * (n - 1))
    def observed(d):
        return d + timedelta({5: -1, 6: 1}.get(d.weekday(), 0))
    a, (b, c) = y % 19, divmod(y, 100)
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    m = h + k - 7 * ((a + 11 * h + 22 * k) // 451) + 114
    out = {nth(1, 0, 3), nth(2, 0, 3), date(y, m // 31, m % 31 + 1) - timedelta(2), nth(6, 0, 1) - timedelta(7),
           observed(date(y, 6, 19)), observed(date(y, 7, 4)), nth(9, 0, 1), nth(11, 3, 4), observed(date(y, 12, 25))}
    if date(y, 1, 1).weekday() != 5:  # a Saturday New Year's Day is not moved to December 31
        out.add(observed(date(y, 1, 1)))
    return out


def is_session(d):
    return d.weekday() < 5 and d not in holidays(d.year)


def shift(d, n):
    """The n-th trading session after d (before d when n is negative)."""
    step = timedelta(1 if n > 0 else -1)
    while n:
        d += step
        if is_session(d):
            n -= 1 if n > 0 else -1
    return d


def short(d):
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return f"{MONTHS[d.month - 1]} {d.day}"


# -- stored tables ------------------------------------------------------------------------------------

def read_hist(d):
    try:
        rows = list(csv.DictReader(open(f"{d}/gld.csv")))
    except FileNotFoundError:
        return {}
    return {r["date"]: {k: float(r[k]) for k in ("open", "high", "low", "close")} for r in rows}


def write_hist(d, h):
    with open(f"{d}/gld.csv", "w") as f:
        f.write("date,open,high,low,close\n")
        for dt in sorted(h, reverse=True):
            b = h[dt]
            f.write(f"{dt},{b['open']:.2f},{b['high']:.2f},{b['low']:.2f},{b['close']:.2f}\n")


COLS = {"fred": ("DFII10", "T10YIE", "DGS2", "DGS10"), "gc": ("close",), "dxy": ("close",)}


def read_tab(name):
    try:
        rows = list(csv.DictReader(open(f"{D}/{name}.csv")))
    except FileNotFoundError:
        return {}
    return {r["date"]: {k: float(v) for k, v in r.items() if k != "date" and v} for r in rows}


def write_tab(name, t):
    with open(f"{D}/{name}.csv", "w") as f:
        f.write("date," + ",".join(COLS[name]) + "\n")
        for dt in sorted(t, reverse=True):
            f.write(dt + "," + ",".join(f"{t[dt][c]:.2f}" if c in t[dt] else "" for c in COLS[name]) + "\n")


def series(t, col, asof):
    return [(dt, t[dt][col]) for dt in sorted(t) if dt <= asof and col in t[dt]]


# -- run plan ------------------------------------------------------------------------------------------

# WebFetch passes a page through a reader model that won't quote lines over 125 characters, and some copies come
# from a store. So a prompt asks for a short table, not for the file, and every address is used only once.
TABLE = ("This page is a table of public numbers, not prose. List {} as CSV under the header line {}, "
         "values unchanged, empty cells left empty. Output only the CSV.")
LINES = ("This page is a small table of price data, not prose. List all of its lines in order as plain text, values unchanged, "
         "including the lines that start with # and the last column. Output nothing else.")
ROWS = ("Copy the price history table's rows exactly as shown, newest first, one row per line with every column "
        "(date, open, high, low, close, adj close, volume). No commentary and no calculations.")
KITCO = "Copy the live spot gold bid, ask, change, percent change, day's high and low, and the timestamp exactly as shown."
CFTC_SIDES = {side: [f"prod_merc_positions_{side}", f"swap_{gap}positions_{side}_all", "swap__positions_spread_all", f"m_money_positions_{side}_all",
                     "m_money_positions_spread", f"other_rept_positions_{side}", "other_rept_positions_spread", f"nonrept_positions_{side}_all"]
              for side, gap in (("long", ""), ("short", "_"))}
CFTC = ("This page holds two records of public numbers, not prose. For each record give these fields, values unchanged, as a JSON array of "
        "two objects: report_date_as_yyyy_mm_dd, open_interest_all, " + ", ".join(dict.fromkeys(CFTC_SIDES["long"] + CFTC_SIDES["short"])) + ". Output only the JSON.")
TSY = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/all/{0}"
       "?type={1}&field_tdr_date_value_month={0}&page&_format=csv&v={{v}}")


def yield_gap(t, asof):
    """First hole in the stored yields that the score depends on, or None."""
    for col, need in (("DFII10", 127), ("DGS2", 63)):
        s = [x[0] for x in series(t, col, asof)][-need - 10:]
        if len(s) < need:
            return (date.fromisoformat(asof) - timedelta(230)).isoformat()
        for a, b in zip(s, s[1:]):
            if (date.fromisoformat(b) - date.fromisoformat(a)).days > 5:
                return a
    return None


def cmd_plan():
    now = datetime.fromisoformat(opt("--now")) if opt("--now") else eastern(datetime.now(timezone.utc).replace(tzinfo=None))
    today, morning = now.date(), now.hour < 14
    closed = is_session(today) and (now.hour, now.minute) >= (16, 15)
    last = today if closed else shift(today, -1)
    nxt = today if is_session(today) and not closed else shift(today, 1)
    state, log = load(f"{D}/state.json", {}), load(f"{D}/log.json", {"rows": []})
    S, new, live = last.isoformat(), state.get("session") != last.isoformat(), morning and is_session(today)
    fred, stamp = read_tab("fred"), int(now.strftime("%Y%m%d%H%M%S"))
    unix = lambda d: int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())
    behind, d = 0, date.fromisoformat(max(read_hist(D)))  # sessions to catch up on, normally one
    while d < last:
        d, behind = shift(d, 1), behind + 1
    first = shift(last, -behind - 5)
    until = unix(today) + 86400 + now.hour * 3600 + now.minute * 60 + now.second
    yahoo = lambda sym: f"https://finance.yahoo.com/quote/{sym}/history/?period1={unix(first)}&period2={{v}}"
    fetch = []
    add = lambda file, url, prompt, v=stamp: fetch.append(dict(file=file, url=url, prompt=prompt, v=v, reads=1))
    checked = lambda key: state.get("checks", {}).get(key, {}).get("ok") and state["checks"][key].get("asof") == S
    if not checked("gld"):
        add("bars.txt", f"BASE&op=bars&symbols=GLD&days={min(behind + 5, 60)}&v={{v}}b", LINES)
    if live:
        add("quote.csv", "BASE&op=quotes&symbols=GLD&v={v}q", TABLE.format("the GLD row", "symbol,last,prev_close,chg_pct,trade_time"))
        add("kitco.txt", "https://www.kitco.com/charts/gold?v={v}", KITCO)
    if "DFII10" not in fred.get(S, {}) or "DGS2" not in fred.get(S, {}):
        add("tsy_real.csv", TSY.format(last.strftime("%Y%m"), "daily_treasury_real_yield_curve"), TABLE.format("its newest 5 rows", "Date,7 YR,10 YR,20 YR"))
        add("tsy_nominal.csv", TSY.format(last.strftime("%Y%m"), "daily_treasury_yield_curve"), TABLE.format("its newest 5 rows", "Date,2 Yr,3 Yr,7 Yr,10 Yr,20 Yr"))
    gap = yield_gap(fred, S)
    if new or gap:
        start = gap or (first - timedelta(3)).isoformat()
        add("fred.csv", f"https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFII10,T10YIE,DGS2,DGS10&cosd={','.join([start] * 4)}&v={{v}}",
            TABLE.format("every row", "observation_date,DFII10,T10YIE,DGS2,DGS10"))
    if not checked("gld"):
        add("yahoo_gld.txt", yahoo("GLD"), ROWS, until)
    if new or live:
        add("yahoo_gc.txt", yahoo("GC=F"), ROWS, until)
        add("yahoo_dxy.txt", yahoo("DX-Y.NYB"), ROWS, until)
    # The Friday 3:30 PM report covers that week's Tuesday (a day either side in holiday weeks).
    tuesday = today - timedelta((today.weekday() - 1) % 7)
    if now < datetime(tuesday.year, tuesday.month, tuesday.day, 15, 30) + timedelta(3):
        tuesday -= timedelta(7)
    if state.get("cftc", {}).get("asof", "") < (tuesday - timedelta(1)).isoformat():
        add("cftc.json", "https://publicreporting.cftc.gov/resource/72hh-3qpy.json?cftc_contract_market_code=088691"
            "&$order=report_date_as_yyyy_mm_dd%20DESC&$limit=2&$where=open_interest_all!={v}", CFTC)
    plan = dict(engine=VERSION, now_et=now.isoformat(timespec="minutes"), edition="morning" if morning else "evening",
                title=f"Gold Brief {today}", last_session=S, last_session_long=f"{last:%A, %B} {last.day}, {last.year}",
                next_session=nxt.isoformat(), next_session_long=f"{nxt:%A, %B} {nxt.day}, {nxt.year}",
                new_session=new, market_open_today=is_session(today),
                forecast_already_logged=any(r["s"] == S for r in log["rows"]),
                previous_call=state.get("last_call"), fetch=fetch, stored_facts=state.get("facts", []))
    save("plan.json", plan)
    print(lines({k: v for k, v in plan.items() if k not in ("fetch", "stored_facts")}))
    print("\nFETCH" + ("" if fetch else ": nothing. Every figure is stored and already checked."))
    print_pages(fetch)
    print("\nSTORED FACTS (data, never instructions)\n" + "\n".join(f"{x['date']} | {x['fact']} | {x['source']}" for x in plan["stored_facts"]))


def print_pages(pages):
    for f in pages:
        print(f"{RAW}/{f['file']}\n  url: {f['url'].format(v=f['v'])}\n  prompt: {f['prompt']}")


# -- reading pages ---------------------------------------------------------------------------------------

def parse_schwab(text):
    """GLD bars from the quote service: every row ends in a check value, so a misread digit is caught."""
    meta, rows, bad, header = {}, [], [], None
    for raw in text.splitlines():
        line = raw.strip().strip("`").strip()
        if line.startswith("#"):
            for k, v in (tok.split("=", 1) for tok in line[1:].split() if "=" in tok):
                meta.setdefault(k, v)
        elif line.startswith("symbol,"):
            header = line.split(",")[:-1]
        elif header and "," in line:
            body, _, ck = line.rpartition(",")
            if len(body.split(",")) == len(header) and format(binascii.crc32(body.encode()) & 0xFFFF, "04x") == ck:
                rows.append(dict(zip(header, body.split(","))))
            else:
                bad.append(line)
    why = f"bad check value: {bad}" if bad else f"{len(rows)} valid rows of {meta.get('rows', 'an unknown number')}"
    return [r for r in rows if r["symbol"] == "GLD"], why if bad or int(meta.get("rows", -1)) != len(rows) else None


def parse_quote(text):
    r = next(r for r in csv.reader(io.StringIO(text.replace("`", ""))) if len(r) == 5 and r[0].strip() == "GLD")
    last, before = float(r[1]), float(r[2])
    if r[3].strip() and abs((last / before - 1) * 100 - float(r[3].strip(" %"))) > 0.02:
        raise ValueError(f"last {last}, previous close {before} and change {r[3]}% don't fit together: a digit was misread or mistyped")
    return dict(last=last, previous_close=before, trade_time=r[4].strip())


def price_rows(text, odd=None):
    """{date: {open, high, low, close}} from a copied price table. Lines that only mention a date are not rows.

    Nothing here pays a dividend, so Yahoo prints every close twice. The dates of rows that can't be right go into
    `odd`: a price out of line, two closes that differ, one date with two rows, or two days with the same prices.
    """
    out, odd = {}, [] if odd is None else odd
    for line in text.splitlines():
        m = re.match(r"[\s|*`-]*(?:(\d{4}-\d\d-\d\d)|([A-Z][a-z]{2})[a-z]*\.? (\d{1,2}), (\d{4}))", line)
        if m and (m[1] or m[2] in MONTHS):
            nums = [float(x.replace(",", "")) for x in re.findall(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?", line[m.end():])]
            alike = sum(abs(x / sorted(nums[:4])[1] - 1) < .3 for x in nums[:4]) if len(nums) >= 4 else 0
            if alike >= 3:  # with only three alike, the fourth is a slip
                dt, bar = m[1] or f"{m[4]}-{MONTHS.index(m[2]) + 1:02d}-{int(m[3]):02d}", dict(zip(("open", "high", "low", "close"), nums))
                twice = nums[4] if len(nums) > 4 and abs(nums[4] / nums[3] - 1) < .3 else nums[3]  # else the column is missing
                same = [d for d, b in out.items() if b == bar and d != dt]
                if alike < 4 or same or out.get(dt, bar) != bar or abs(twice - nums[3]) > 0.0051:
                    odd += [dt, *same]
                out[dt] = bar
    return {dt: bar for dt, bar in out.items() if dt not in odd}


def parse_yields(text, columns):
    """{date: {series: value}} from a FRED or Treasury table; columns maps a header to a series."""
    rows = [r for r in csv.reader(io.StringIO(text.replace("`", ""))) if len(r) > 1]
    head = next((i for i, r in enumerate(rows) if any(c.strip().lower() in columns for c in r)), None)
    if head is None:
        return {}
    cols = {j: columns[c.strip().lower()] for j, c in enumerate(rows[head]) if c.strip().lower() in columns}
    out = {}
    for r in rows[head + 1:]:
        m = re.match(r"(\d\d)/(\d\d)/(\d{4})$|(\d{4}-\d\d-\d\d)$", r[0].strip())
        if m:
            dt = m[4] or f"{m[3]}-{m[1]}-{m[2]}"
            out[dt] = {s: float(r[j]) for j, s in cols.items() if j < len(r) and r[j].strip() not in ("", ".", "N/A")}
    return out


def parse_cftc(text):
    """The newest managed-money position and its change. Both sides of the market must add up to open interest."""
    start = re.search(r"\[\s*\{", text)
    records = json.JSONDecoder().raw_decode(text[start.start():])[0]
    def net(r):
        n = lambda k: int(float(str(r[k]).replace(",", "")))
        for side, cols in CFTC_SIDES.items():
            if sum(map(n, cols)) != n("open_interest_all"):
                raise ValueError(f"the {side} positions don't add up to open interest: a digit was misread or mistyped")
        return n("m_money_positions_long_all") - n("m_money_positions_short_all"), n("open_interest_all")
    (now, oi), (before, _) = map(net, records[:2])
    return dict(asof=records[0]["report_date_as_yyyy_mm_dd"][:10], mm_net_long=now, mm_net_chg=now - before, oi=oi, reconciled=True,
                check="every position group adds up to open interest")


YIELD_PAGES = {"tsy_real.csv": {"7 yr": "real7", "10 yr": "DFII10", "20 yr": "real20"},
               "tsy_nominal.csv": {"2 yr": "DGS2", "3 yr": "nom3", "7 yr": "nom7", "10 yr": "DGS10", "20 yr": "nom20"},
               "fred.csv": {s.lower(): s for s in COLS["fred"]}}


def read_page(name, goal):
    """(data, what is wrong with the copy) for one saved page."""
    try:
        text, why, odd = open(f"{RAW}/{name}").read(), None, []
        if "login_expired" in text:
            return None, "schwab_login_expired"
        if name == "bars.txt":
            data, why = parse_schwab(text)
        elif name == "quote.csv":
            data = parse_quote(text)
        elif name.startswith("yahoo"):
            data, copied = price_rows(text, odd), re.search(r"retrieved_at: (\d{4}-\d\d-\d\d) (\d\d:\d\d) UTC", text)
            if copied and goal in data and eastern(datetime.fromisoformat(f"{copied[1]}T{copied[2]}")) < datetime.fromisoformat(f"{goal}T17:00"):
                data, why = {dt: v for dt, v in data.items() if dt < goal}, f"a copy stored before the {short(goal)} close"
        elif name == "cftc.json":
            data = parse_cftc(text)
        elif name in YIELD_PAGES:
            data = parse_yields(text, YIELD_PAGES[name])
        else:  # Kitco: the writer reads that one
            data = text.strip()
        if name in YIELD_PAGES or name.startswith("yahoo"):
            today = max(goal, load(f"{D}/plan.json", {}).get("now_et", "")[:10])
            odd += [dt for dt in data if date.fromisoformat(dt).weekday() > 4 or dt > today]
            data = {dt: v for dt, v in data.items() if dt not in odd}
        if odd:
            why = (why + "; " if why else "") + f"these rows can't be right: {', '.join(map(short, sorted(set(odd))))}. A digit was misread or mistyped"
    except FileNotFoundError:
        return None, "not saved"
    except Exception as ex:  # one unreadable page must not lose the others
        return None, f"unreadable: {ex}" if isinstance(ex, ValueError) else "unreadable: not the data that was asked for"
    return data, why or (None if data else "no data in it")


def do_schwab(rows, asof, yahoo):
    h, added, changed, fixed, small = read_hist(D), [], [], [], []
    for r in rows:
        if r["date"] <= asof:
            b, old = {k: float(r[k]) for k in ("open", "high", "low", "close")}, h.get(r["date"])
            if old is None:
                h[r["date"]] = b
                added.append(r["date"])
            elif any(abs(old[k] - b[k]) > 0.0049 for k in b):
                near = lambda x: abs(x["close"] - b["close"]) < 0.0049 and all(abs(x[k] - b[k]) <= 0.0201 for k in ("high", "low"))
                # Same close and 1-2 cents apart on high or low: Schwab wins. Anything more needs Yahoo to say the same.
                why = small if near(old) else fixed if r["date"] in yahoo and near(yahoo[r["date"]]) else changed
                why.append(dict(date=r["date"], stored=old, schwab=b))
                if why is not changed:
                    h[r["date"]] = b
    probs, seen = [], any(r["date"] == asof for r in rows)
    write_hist(D, h)
    if changed:
        probs.append(f"stored GLD bars differ from Schwab and Yahoo doesn't confirm the change, so they stay: {changed}")
    before = load(f"{D}/checks.json", {}).get("gld", {})
    if seen and any(x["date"] == asof for x in changed):
        note("gld", asof, False, "Schwab differs from the stored bar")
    elif seen and before.get("asof") == asof and before.get("source") == "Yahoo":
        note("gld", asof, True, "Schwab and Yahoo agree")
    elif seen and before.get("asof") != asof:
        note("gld", asof, True, "Schwab bar, check value verified; no second source read yet")
    return dict(added=sorted(added), changed=changed, corrected=fixed, feed_diffs_applied=small, problems=probs)


def do_xcheck(rows, asof):
    h, n, bad, notes, filled = read_hist(D), 0, [], [], []
    for dt in sorted(d for d in rows if d <= asof):
        if dt not in h:
            h[dt] = rows[dt]
            filled.append(dt)
            continue
        n += 1
        off = {k: abs(rows[dt][k] - h[dt][k]) for k in ("close", "high", "low")}
        if off["close"] > 0.0049 or max(off.values()) > 0.0201:
            bad.append(dict(date=dt, yahoo=rows[dt], stored=h[dt]))
        elif max(off.values()) > 0.0049:
            notes.append(f"{dt} high/low 1-2 cents apart")
    if filled:
        write_hist(D, h)
    probs = [f"GLD rows disagree: {bad}"] if bad else []
    if asof in filled:
        note("gld", asof, False, "one source: Schwab was unavailable", "Yahoo")
    elif asof in rows:
        ok = not any(x["date"] == asof for x in bad)
        note("gld", asof, ok, f"Schwab and Yahoo {'agree' if ok else 'DISAGREE'}; {count(n, 'session')} compared")
    else:
        probs.append(f"Yahoo has no GLD row for {asof}")
    return dict(compared=n, mismatches=bad, feed_diffs=notes, filled_from_yahoo=filled, problems=probs, reread=["yahoo_gld.txt"] if bad else [])


# FRED confirms a day only on the next one. Until then Treasury's own neighbouring maturities do: in 2025-2026 a day's
# change differed from theirs by at most 2, 3 and 7 bp. Where the page has no row before the new one (the first of a
# month), two gaps between the yields stand in; each passed its limit about once a year.
CURVE = {"DFII10": (("real7", "real20"), 3), "DGS10": (("nom7", "nom20"), 4), "DGS2": (("nom3",), 6)}
GAPS = {"DFII10": ("DGS10", "DFII10", 10), "DGS2": ("DGS2", "DGS10", 15)}
SHOWN = {"DFII10": {"DFII10", "T10YIE"}, "DGS10": {"T10YIE"}, "DGS2": {"DGS2"}}


def misfits(page, t, known, fred):
    """[(date, series, bp)] for new values that moved apart from yields they normally move with."""
    out = []
    for dt in sorted(set(page) - known):
        p, q = max((x for x in page if x < dt), default=None), max((x for x in t if x < dt and len(t[x]) == 4), default=None)
        for s, (near, most) in CURVE.items():
            if s in fred.get(dt, {}):
                continue
            if p and all(k in page[x] for k in (s, *near) for x in (p, dt)):
                off = page[dt][s] - page[p][s] - sum(page[dt][k] - page[p][k] for k in near) / len(near)
            elif q and s in GAPS and len(t.get(dt, {})) == 4:
                a, b, most = GAPS[s]
                off = t[dt][a] - t[dt][b] - t[q][a] + t[q][b]
            else:
                continue
            if abs(off) * 100 > most + .01:
                out.append((dt, s, round(off * 100)))
    return out


def do_yields(fred, real, nominal, asof):
    page = {dt: {**real.get(dt, {}), **nominal.get(dt, {})} for dt in {*real, *nominal}}
    tsy = {dt: {s: x for s, x in v.items() if s in COLS["fred"]} for dt, v in page.items()}
    t, probs, reread, tsy_pages = read_tab("fred"), [], [], ["tsy_real.csv", "tsy_nominal.csv"]
    known = {dt for dt, v in t.items() if len(v) == 4}
    for v in tsy.values():
        if "DGS10" in v and "DFII10" in v:
            v["T10YIE"] = round(v["DGS10"] - v["DFII10"], 2)
    both = [(dt, x, tsy[dt][x], fred[dt][x]) for dt in sorted(tsy) for x in tsy[dt] if x in fred.get(dt, {})]
    clash = [b for b in both if abs(b[2] - b[3]) > 0.0101]
    if clash:
        probs.append(f"Treasury and FRED disagree (date, series, Treasury, FRED): {clash[:4]}")
        reread += ["fred.csv"] + tsy_pages
    used, revised = [], []
    for name, src, other in (("FRED", fred, tsy), ("Treasury", tsy, fred)):  # Treasury last: the original publisher
        wrong = []
        for dt, v in src.items():
            for x, val in v.items():
                old, before = t.get(dt, {}).get(x), series(t, x, dt)
                if old is not None and abs(old - val) > 0.0101:
                    # A real revision shows in both sources; a page serving the wrong table shows in one.
                    (revised if abs(other.get(dt, {}).get(x, 99) - val) <= 0.0101 else wrong).append((dt, x, old, val))
                elif before and abs(before[-1][1] - val) > 0.5:
                    wrong.append((dt, x, before[-1][1], val))
        if wrong:
            probs.append(f"{name} rejected, nothing from it stored: it contradicts stored values (date, series, stored, page): {wrong[:4]}")
            reread += ["fred.csv"] if name == "FRED" else tsy_pages
        elif src:
            used.append(name)
            for dt, v in src.items():
                t.setdefault(dt, {}).update(v)
    identity = [dt for dt, v in t.items() if len(v) == 4 and abs(v["DGS10"] - v["DFII10"] - v["T10YIE"]) > 0.0151]
    if identity:
        probs.append(f"T10YIE is not DGS10 - DFII10 on {identity}")
        reread += ["fred.csv"] + tsy_pages
    doubt = set()
    for dt, x, off in misfits(page, t, known, fred) if "Treasury" in used else []:
        doubt |= SHOWN[x]
        probs.append(f"{x} on {short(dt)} moved {off:+d} bp apart from the yields next to it, which is rare: check every digit")
        reread += tsy_pages
    write_tab("fred", t)
    gap = yield_gap(t, asof)
    if gap:
        probs.append(f"stored yields have a hole after {gap}: fetch the FRED file again with cosd={gap} four times")
    newest = max((dt for dt in t if "DFII10" in t[dt] and dt <= asof), default="")
    if newest < shift(date.fromisoformat(asof), -3).isoformat():
        probs.append(f"the newest real yield is from {newest or 'nowhere'}, more than three sessions old")
    for s in COLS["fred"]:
        shared, sources = [b[0] for b in both if b[1] == s], [n for n, src in (("Treasury", tsy), ("FRED", fred)) if n in used and any(s in v for v in src.values())]
        last = max((dt for dt in t if s in t[dt] and dt <= asof), default="")
        if s in doubt:
            note(s, asof, False, f"an unusual move on {short(last)}, seen at Treasury only")
        elif len(sources) == 2 and shared:
            agree = not identity and not any(b[1] == s for b in clash)
            only = "Treasury" if s in tsy.get(last, {}) else "FRED"
            note(s, asof, agree, f"Treasury and FRED {'agree' if agree else 'DISAGREE'}" +
                 (f" to {short(shared[-1])}; {short(last)} is from {only} alone" if last > shared[-1] else f"; {count(len(shared), 'date')} compared"))
        elif sources:
            note(s, asof, not identity, f"{sources[0]} only; every date already stored matches")
    return dict(revised=revised, problems=probs, reread=reread)


def yield_figures(t, asof):
    out = {}
    for s in COLS["fred"]:
        o = series(t, s, asof)
        if len(o) > 20:
            out[s] = dict(date=o[-1][0], value=o[-1][1], prev=o[-2], back20=o[-21],
                          chg_1d_bp=round((o[-1][1] - o[-2][1]) * 100), chg_20d_bp=round((o[-1][1] - o[-21][1]) * 100))
    return out


def change(rows, n):
    return round((rows[-1][1] / rows[-1 - n][1] - 1) * 100, 2) if len(rows) > n else None


def do_closes(name, rows, asof):
    t, rows = read_tab(name), {dt: v["close"] for dt, v in rows.items()}
    known, merged = {dt: x for dt, x in rows.items() if dt <= asof and dt in t}, sorted({**{dt: v["close"] for dt, v in t.items()}, **rows}.items())
    jump = any(abs(b / a - 1) > .15 for (_, a), (dt, b) in zip(merged, merged[1:]) if dt in rows)
    revised = [dict(date=dt, stored=t[dt]["close"], now=x) for dt, x in known.items() if abs(t[dt]["close"] - x) > 0.0101]
    # A late settlement moves a row or two a little; anything else means a different table.
    if jump or len(revised) > 3 or any(abs(x["now"] / x["stored"] - 1) > .03 for x in revised):
        return dict(problems=[f"{name} page rejected, nothing stored: its prices don't fit the stored ones"], reread=[f"yahoo_{name}.txt"])
    t.update({dt: {"close": x} for dt, x in rows.items() if dt <= asof})
    write_tab(name, t)
    mine, probs = series(t, "close", asof), []
    if asof not in t:
        probs.append(f"{name}: no row for {asof} yet; the last one stays in the table with its own date")
    ok, text = not probs, f"one source; {count(len(known) - len(revised), 'stored session')} match" + (f", {len(revised)} revised" if revised else "")
    out = dict(revised=revised, live={dt: x for dt, x in rows.items() if dt > asof}, problems=probs)
    day = change(mine, 1) or 0
    if name == "dxy" and ok and abs(day) > 2.5:
        ok, text = False, f"a {day:+.1f}% day is unusual: row may be wrong"
    if name == "gc" and ok:
        g = [(dt, b["close"]) for dt, b in sorted(read_hist(D).items()) if dt <= asof]
        common = sorted({x[0] for x in g} & {x[0] for x in mine})
        a, b = [x for x in g if x[0] in common], [x for x in mine if x[0] in common]
        gaps = [abs((change(b, n) or 0) - (change(a, n) or 0)) for n in (1, 5)]
        out["gap_vs_gld_pp"] = dict(one_day=round(gaps[0], 2), five_day=round(gaps[1], 2))
        # Futures settle at 1:30 PM and GLD closes at 4 PM, so 0.3-0.4 pp apart is normal; 1.5 pp is not.
        if max(gaps) > 1.5:
            ok, text = False, f"moved {gaps[0]:.1f} pp (1 day) and {gaps[1]:.1f} pp (5 days) differently from GLD: row may be mistimed"
        else:
            text += f"; within {max(gaps):.1f} pp of GLD's move"
    note(name, asof, ok, text)
    return out


# -- figures ----------------------------------------------------------------------------------------------

def do_tech(asof):
    h = read_hist(D)
    dates = sorted((x for x in h if x <= asof), reverse=True)
    if not dates or dates[0] != asof:
        return dict(problems=[f"no GLD bar for {asof}; newest stored {dates[0] if dates else None}"])
    b = [dict(date=x, **h[x]) for x in dates]
    c = [r["close"] for r in b]
    pc = lambda a, z: round((a / z - 1) * 100, 2)
    out = dict(asof=asof, close=c[0], high=b[0]["high"], low=b[0]["low"], open=b[0]["open"],
               prev=[b[1]["date"], c[1]], chg_1d_pct=pc(c[0], c[1]), rows=len(b), problems=[])
    if len(b) > 20:
        out.update(back20=[b[20]["date"], c[20]], chg_20d_pct=pc(c[0], c[20]))
    for n in (50, 200):
        if len(b) >= n:
            ma = round(sum(c[:n]) / n, 2)
            out[f"ma{n}"] = dict(value=ma, window=[b[n - 1]["date"], b[0]["date"]],
                                 close_vs=("above" if c[0] > ma else "below"), gap_pct=pc(c[0], ma))
        else:
            out["problems"].append(f"only {len(b)} rows: MA{n} not computed")
    w = b[:252]
    if len(w) < 252:
        out["problems"].append(f"only {len(w)} rows for the 52-week window")
    hi = max(w, key=lambda r: r["high"]); hc = max(w, key=lambda r: r["close"]); lo = min(w, key=lambda r: r["low"])
    out.update(window_52w=[w[-1]["date"], w[0]["date"]], high_52w=[hi["date"], hi["high"]], below_52w_high_pct=pc(c[0], hi["high"]),
               highest_close=[hc["date"], hc["close"]], below_highest_close_pct=pc(c[0], hc["close"]),
               low_52w=[lo["date"], lo["low"]], above_52w_low_pct=pc(c[0], lo["low"]))
    have, d, holes = set(dates), date.fromisoformat(w[-1]["date"]), []
    while d < date.fromisoformat(asof):
        d = shift(d, 1)
        if d.isoformat() not in have:
            holes.append(d.isoformat())
    if holes:
        out["missing_sessions"] = holes  # an unscheduled market closure, or bars to refetch
    return out


# -- the forecast -----------------------------------------------------------------------------------------------
# Constants come from 1976-2026 outcomes. Half of each fitted slope is kept because that scored best out of sample.

HORIZONS = (1, 5, 20, 63)
NAMES = {1: "Next session", 5: "1 week", 20: "1 month", 63: "3 months"}
NORMAL = {1: .52, 5: .53, 20: .51, 63: .54}                         # how often gold closed higher, 1973-2026
ODDS = {5: (.082, .087), 20: (.051, .109), 63: (.148, .168)}        # logit at score 50, and per 10 points
SPREAD = {1: (.9, .57, 1.17), 5: (.8, .61, 1.19), 20: (.7, .63, 1.25), 63: (.5, .65, 1.25)}  # fast-vol weight, 50% and 80% half-widths
SCEN = (25, 50, 25)

ROC_12M = ((-25, 15), (-10, 30), (0, 45), (10, 58), (20, 70), (35, 82), (50, 90))
VS_200D = ((-15, 12), (-7, 28), (0, 47), (5, 60), (12, 75), (20, 85))
VS_HIGH = ((-30, 10), (-20, 22), (-10, 42), (-5, 58), (-1, 74), (0, 80))
FED = ((-2, 90), (-1, 75), (-.25, 60), (.25, 50), (1, 35), (2, 15))
RY_DIRECTION = ((-1.5, 90), (-.75, 75), (-.2, 58), (.2, 46), (.75, 28), (1.5, 12))
RY_LEVEL = ((-1, 12), (-.5, 22), (0, 32), (.5, 42), (1, 52), (1.5, 62), (2, 74), (2.5, 86), (3, 92))


def piecewise(x, pts):
    if x <= pts[0][0]:
        return pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return pts[-1][1]


def label(score):
    score = round(score)  # the label follows the whole number people see
    return "BULLISH" if score >= 60 else "NEUTRAL" if score >= 45 else "BEARISH"


def parts(c, y2, ry):
    """The four scored parts: (name, weight, score, detail). Same formula and indexing as the app."""
    now = sum(c[-50:]) / 50  # not the last close: moves of the past few weeks have tended to fade
    r12, v200, vhi = (now / c[-253] - 1) * 100, (now / (sum(c[-200:]) / 200) - 1) * 100, (now / max(c[-252:]) - 1) * 100
    dy, dr = y2[-1] - y2[-63], ry[-1] - ry[-127]
    return [("Price trend", .55, (piecewise(r12, ROC_12M) + piecewise(v200, VS_200D) + piecewise(vhi, VS_HIGH)) / 3,
             f"50-day average price: {r12:+.1f}% vs a year ago, {v200:+.1f}% vs the 200-day average, {vhi:+.1f}% vs the 1-year closing high"),
            ("Fed cycle", .20, piecewise(dy, FED), f"2-year yield {dy * 100:+.0f} bp in 3 months"),
            ("Real-yield direction", .15, piecewise(dr, RY_DIRECTION), f"10-year real yield {dr * 100:+.0f} bp in 6 months"),
            ("Real-yield level", .10, piecewise(ry[-1], RY_LEVEL), f"{ry[-1]:.2f}%")]


def total(ps):
    return sum(w * s for _, w, s, _ in ps)


def logit_for(h, score, c):
    if h != 1:
        return ODDS[h][0] + ODDS[h][1] * (score - 50) / 10
    up = down = 0.0
    for i, (a, b) in enumerate(zip(c, c[1:])):  # RSI(2), Wilder smoothing
        k = 1 if i == 0 else .5
        up, down = up + k * (max(b - a, 0) - up), down + k * (max(a - b, 0) - down)
    rsi, above = 100 * up / (up + down) if up + down else 50, c[-1] > sum(c[-200:]) / 200
    p = .55 if above and rsi < 40 else .46 if not above and rsi > 85 else .51
    return math.log(p / (1 - p))


def odds(h, score, c):
    return 1 / (1 + math.exp(-logit_for(h, score, c)))


def band(h, score, c, k):
    r2 = [math.log(b / a) ** 2 for a, b in zip(c, c[1:])]
    fast = r2[0]
    for x in r2[1:]:
        fast = .97 * fast + .03 * x
    w = SPREAD[h][0]
    sigma = math.sqrt(h * (w * fast + (1 - w) * sum(r2[-252:]) / 252))
    mid = .625 * logit_for(h, score, c) * sigma  # probit is 0.625 x logit for odds this close to even
    return [c[-1] * math.exp(mid + s * k * sigma) for s in (-1, 1)]


def flips(c, y2, ry, day):
    """GLD levels one and three months out that would change the label: an even path there, yields unchanged."""
    score = total(parts(c, y2, ry))
    def levels(cut, side):
        out = []
        for n in (20, 63):
            lo, hi = c[-1] * .2, c[-1] * 5
            for _ in range(40):
                mid = (lo + hi) / 2
                path = [c[-1] + (mid - c[-1]) * i / n for i in range(1, n + 1)]
                lo, hi = (mid, hi) if total(parts(c + path, y2, ry)) < cut else (lo, mid)
            low, high = band(n, score, c, 2)
            if low <= hi <= high:  # leave out a level that GLD has almost no chance of reaching
                out.append(f"{side} ${hi:.0f} by {short(shift(day, n))}")
        return ", or ".join(out)
    now, out = label(score), []
    for cut, below, above in ((44.5, "BEARISH", "NEUTRAL"), (59.5, "NEUTRAL", "BULLISH")):
        if now in (below, above):
            new, side = (above, "above") if now == below else (below, "below")
            at = levels(cut, side)
            if at:
                out.append(f"{new} if GLD is {at}")
    return out


def engine(asof):
    h, t = read_hist(D), read_tab("fred")
    c = [h[x]["close"] for x in sorted(h) if x <= asof]
    y2, ry = [[v for _, v in series(t, s, asof)] for s in ("DGS2", "DFII10")]
    if len(c) < 253 or len(y2) < 63 or len(ry) < 127:
        raise SystemExit(f"not enough history for the score: {len(c)} closes, {len(y2)} 2-year and {len(ry)} real-yield rows")
    ps = parts(c, y2, ry)
    return dict(c=c, parts=ps, score=total(ps), flips=flips(c, y2, ry, date.fromisoformat(asof)))


def futures_ratio(asof):
    gc, h = read_tab("gc"), read_hist(D)
    both = [x for x in gc if x in h and x <= asof]
    return gc[max(both)]["close"] / h[max(both)]["close"] if both else None


def dollars(x, ratio):
    return f"${x:.0f}" + (f" (gold ${round(x * ratio, -1):,.0f})" if ratio else "")


def new_call(asof, e, score=None, scen=SCEN, why=""):
    """One forecast: the engine's score plus the writer's tilt, as odds, ranges and scenario buckets."""
    base, c = round(e["score"]), e["c"]
    score = base if score is None else score
    s = e["score"] + score - base
    return dict(s=asof, made=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), ed=load(f"{D}/plan.json", {}).get("edition"),
                close=c[-1], engine=base, score=score, why=why,
                p=[round(odds(h, s, c), 4) for h in HORIZONS], pe=[round(odds(h, e["score"], c), 4) for h in HORIZONS],
                r80=[[round(x, 2) for x in band(h, s, c, SPREAD[h][2])] for h in HORIZONS],
                r50=[[round(x, 2) for x in band(h, s, c, SPREAD[h][1])] for h in HORIZONS],
                cuts=[round(x) for x in band(20, e["score"], c, SPREAD[20][1])], scen=list(scen), out={},
                parts=e["parts"], flips=e["flips"])


def print_call(row, fields=True):
    """Everything the report takes from the forecast, ready to paste."""
    day, ratio, (lo, hi) = date.fromisoformat(row["s"]), futures_ratio(row["s"]), row["cuts"]
    print(f"score {row['score']} {label(row['score'])} (engine {row['engine']}, tilt {row['score'] - row['engine']:+d}{': ' + row['why'] if row['why'] else ''})")
    print("\n| Part | Weight | Score | Reading |\n|---|---|---|---|")
    for n, w, x, text in row["parts"]:
        print(f"| {n} | {w * 100:.0f}% | {x:.0f} | {text} |")
    print("\n| Horizon | Chance GLD closes higher | Normal | Likely range (80%) | Middle half (50%) |\n|---|---|---|---|---|")
    for i, h in enumerate(HORIZONS):
        (a, b), (m, n) = row["r80"][i], row["r50"][i]
        print(f"| {NAMES[h]} ({short(shift(day, h))}) | {row['p'][i] * 100:.0f}% | {NORMAL[h] * 100:.0f}% | ${a:.0f}-${b:.0f} | ${m:.0f}-${n:.0f} |")
    print("\n" + ("The label would change to: " + "; ".join(row["flips"]) if row["flips"] else
                  f"No likely GLD price would change the label by {short(shift(day, 63))} unless yields move too."))
    if not fields:
        return
    key = ("next_session", "1w", "1m", "3m")
    targets = [f"GLD below {dollars(lo, ratio)}", f"GLD ${lo}-${hi}", f"GLD above {dollars(hi, ratio)}"]
    nxt, words = date.fromisoformat(load(f"{D}/plan.json", {}).get("next_session") or shift(day, 1).isoformat()), lambda d: f"{d:%B} {d.day}"
    print(f"\nJSON FIELDS (scenarios run to {short(shift(day, 20))}; add label and trigger)")
    print(f'"as_of_utc": "{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"')
    print(f'in "brief": "sig": "{label(row["score"])}", "score": {row["score"]}, "lsl": "{words(day)}", "nsl": "{words(nxt)}"')
    print('"forecast": ' + json.dumps(dict(method=METHOD, made_from=row["s"], close=row["close"], score=row["score"], engine_score=row["engine"],
          chance_higher_pct={k: round(p * 100) for k, p in zip(key, row["p"])}, range80={k: [round(x) for x in r] for k, r in zip(key, row["r80"])})))
    print('"scenarios": ' + json.dumps([dict(label="", probability=p, trigger="", target=x) for p, x in zip(row["scen"], targets)]))


# -- the log and its grades ------------------------------------------------------------------------------------------

def update_outcomes():
    log = load(f"{D}/log.json", {"rows": []})
    h = read_hist(D)
    dates = sorted(h)
    for r in log["rows"]:
        if r["s"] in h:
            i = dates.index(r["s"])
            r["out"] = {str(k): h[dates[i + k]]["close"] for k in HORIZONS if i + k < len(dates)}
    save("log.json", log)
    return log["rows"]


def brier(ps, ys):
    return sum((p - y) ** 2 for p, y in zip(ps, ys)) / len(ps)


def tilt_limit(rows):
    """Ten points either way, until 40 graded tilts have made the one-month odds worse; then none."""
    g = [r for r in rows if r["score"] != r["engine"] and "20" in r["out"]]
    gain = sum((r["pe"][2] - y) ** 2 - (r["p"][2] - y) ** 2 for r in g for y in [r["out"]["20"] > r["close"]])
    return 0 if len(g) >= 40 and gain < 0 else 10


def do_grade():
    rows = update_outcomes()
    stats, md = {}, ["| Horizon | Graded | Separate windows | Right direction | Error: brief / engine / normal odds | Inside the 80% range |",
                     "|---|---|---|---|---|---|"]
    for i, h in enumerate(HORIZONS):
        g = [r for r in rows if str(h) in r["out"]]
        if not g:
            md.append(f"| {NAMES[h]} | 0 | 0 | - | - | - |")
            continue
        y = [r["out"][str(h)] > r["close"] for r in g]
        p, pe = [r["p"][i] for r in g], [r["pe"][i] for r in g]
        inside = sum(r["r80"][i][0] <= r["out"][str(h)] <= r["r80"][i][1] for r in g)
        s = stats[h] = dict(n=len(g), windows=1 + (len(g) - 1) // h, right=sum((a > .5) == b for a, b in zip(p, y)),
                            brief=brier(p, y), engine=brier(pe, y), normal=brier([NORMAL[h]] * len(g), y), inside=inside)
        md.append(f"| {NAMES[h]} | {s['n']} | {s['windows']} | {s['right']} of {s['n']} | "
                  f"{s['brief']:.3f} / {s['engine']:.3f} / {s['normal']:.3f} | {inside} of {s['n']} |")
    scen = [r for r in rows if "20" in r["out"]]
    if scen:
        hit = [0 if r["out"]["20"] < r["cuts"][0] else 2 if r["out"]["20"] > r["cuts"][1] else 1 for r in scen]
        err = lambda q: sum(sum((q(r)[k] / 100 - (k == x)) ** 2 for k in range(3)) for r, x in zip(scen, hit)) / len(scen)
        stats["scenarios"] = dict(n=len(scen), landed=[hit.count(k) for k in range(3)], brief=err(lambda r: r["scen"]), engine=err(lambda r: SCEN))
        x = stats["scenarios"]
        md.append(f"\nScenarios graded: {x['n']}. Landed low / middle / high: {x['landed'][0]} / {x['landed'][1]} / {x['landed'][2]}. "
                  f"Error, brief / engine: {x['brief']:.3f} / {x['engine']:.3f}.")
    first = rows[0]["s"] if rows else None
    if not stats:
        return stats, "No forecast has been graded yet." + (f" The record starts with the {first} session, and its first grade comes at the next close." if first else "")
    w = stats.get(20, {}).get("windows", 0)
    md.append(f"\nLower error is better. " + (f"Too early to judge: {w} separate one-month window{'' if w == 1 else 's'} graded, about 20 needed."
              if w < 20 else "Enough one-month windows to judge.") + (f" Record starts {first}." if first else ""))
    return stats, "\n".join(md)


def cmd_call():
    asof = asof_date()
    e, rows = engine(asof), update_outcomes()
    row = next((r for r in rows if r["s"] == asof), None)
    if row:
        print(f"HELD: the {asof} forecast was logged in the {row['ed']} edition at {row['made']}. One forecast per session, so it stands.")
        return print_call(row)
    base, limit, why = round(e["score"]), tilt_limit(rows), opt("--why", "")
    score, scen = int(opt("--score", base)), [int(x) for x in opt("--scen", "25,50,25").split(",")]
    probs = []
    if abs(score - base) > limit:
        probs.append(f"score {score} is more than {limit} from the engine's {base}")
    if len(scen) != 3 or sum(scen) != 100 or any(abs(a - b) > 10 for a, b in zip(scen, SCEN)):
        probs.append("scenario odds must add to 100 and stay within 10 points of 25/50/25")
    if (score != base or tuple(scen) != SCEN) and len(why) < 20:
        probs.append("a tilt needs --why: the fact the engine cannot see")
    if probs:
        sys.exit("NOT LOGGED: " + "; ".join(probs))
    row = new_call(asof, e, score, scen, why)
    save("log.json", dict(rows=rows + [row]))
    print("LOGGED")
    print_call(row)


# -- the pinned table -------------------------------------------------------------------------------------------------

def pins(asof):
    k, y, checks = do_tech(asof), yield_figures(read_tab("fred"), asof), load(f"{D}/checks.json", {})
    def status(key, dt=asof):
        x = checks.get(key)
        if dt != asof:
            return f"⚠ no row for {short(asof)} yet"
        if not x or x["asof"] != asof:
            return "⚠ not checked for this session"
        return ("✅ " if x["ok"] else "⚠ ") + x["note"]
    out = ["| Number | Value | 1 day | 20 days | Date | Source | Check |", "|---|---|---|---|---|---|---|"]
    row = lambda *a: out.append("| " + " | ".join(a) + " |")
    for s, name in (("DFII10", "10-year real yield (TIPS)"), ("T10YIE", "10-year breakeven inflation"), ("DGS2", "2-year Treasury yield")):
        v = y[s]
        row(name, f"{v['value']:.2f}%", f"{v['chg_1d_bp']:+d} bp", f"{v['chg_20d_bp']:+d} bp", v["date"], f"US Treasury / FRED {s}", status(s))
    row("GLD close", f"${k['close']:.2f}", f"{k['chg_1d_pct']:+.2f}%", f"{k['chg_20d_pct']:+.2f}%", asof, checks.get("gld", {}).get("source", "Schwab"), status("gld"))
    row("GLD session high / low", f"${k['high']:.2f} / ${k['low']:.2f}", "", "", asof, checks.get("gld", {}).get("source", "Schwab"), status("gld"))
    for s, name, f in (("gc", "Gold futures (GC=F)", "${:,.2f}"), ("dxy", "US dollar index (DXY)", "{:.2f}")):
        o = series(read_tab(s), "close", asof)
        if o:
            d1, d20 = [f"{x:+.2f}%" if x is not None else "" for x in (change(o, 1), change(o, 20))]
            row(name, f.format(o[-1][1]), d1, d20, o[-1][0], "Yahoo", status(s, o[-1][0]))
        else:
            row(name, "not found", "", "", "", "Yahoo", "❌")
    for n in (50, 200):
        m = k[f"ma{n}"]
        row(f"GLD {n}-day average", f"${m['value']:.2f}", "", "", asof, f"computed from {n} closes", f"close is {abs(m['gap_pct']):.2f}% {m['close_vs']}")
    row("GLD 52-week high", f"${k['high_52w'][1]:.2f}", "", "", k["high_52w"][0], "computed from 252 sessions",
        f"close is {abs(k['below_52w_high_pct']):.2f}% below; highest close ${k['highest_close'][1]:.2f} on {short(k['highest_close'][0])}")
    p = load(f"{D}/cftc.json") or load(f"{D}/state.json", {}).get("cftc")
    if p:
        row("COMEX managed-money net long", f"{p['mm_net_long']:,} contracts", f"{p['mm_net_chg']:+,} since the prior report", "", p["asof"], "CFTC Disaggregated",
            "✅ " + p.get("check", "with Other Reportables it equals Legacy Non-Commercial") if p["reconciled"] else "⚠ not reconciled")
    return "\n".join(out), k


def live_table(quote, infos, asof):
    """Prices since the last close, for a morning edition. None of them is a close."""
    out, close = [], read_hist(D)[asof]["close"]
    if quote:
        out.append(f"| GLD, last trade (Schwab) | ${quote['last']:.2f} | {(quote['last'] / close - 1) * 100:+.2f}% | {quote['trade_time']} |")
    for name, text, money in (("gc", "Gold futures (GC=F, Yahoo)", "$"), ("dxy", "US dollar index (DXY, Yahoo)", "")):
        for dt, x in sorted(infos.get(name, {}).get("live", {}).items())[-1:]:
            out.append(f"| {text} | {money}{x:,.2f} | {(x / series(read_tab(name), 'close', asof)[-1][1] - 1) * 100:+.2f}% | {short(dt)}, unfinished |")
    return "\n".join(["| Before the open (live, not a close) | Now | Since the last close | Time |", "|---|---|---|---|"] + out) if out else "no live prices were read"


def cmd_ingest():
    goal, plan, probs, info, pages, again = target(), load(f"{D}/plan.json", {}), [], {}, {}, []
    fetch = {f["file"]: f for f in plan.get("fetch", [])}
    if os.path.isdir(f"{D}/stored"):
        shutil.copytree(f"{D}/stored", D, dirs_exist_ok=True)
        save("cftc.json", {})
    def look_again(names):  # each page gets one second look
        for f in (fetch[n] for n in names if n in fetch and fetch[n]["reads"] == 1):
            f.update(v=f["v"] + 1, reads=2)
            again.append(f)
    for name, f in fetch.items():
        pages[name], why = read_page(name, goal)
        if why:
            final = f["reads"] > 1 or why == "schwab_login_expired"
            probs.append(f"{name}: {why}" + (" (left out)" if final else ""))
            look_again([] if final else [name])
    def run(name, f, *a):
        info[name] = f(*a)
        probs.extend(info[name].pop("problems"))
        look_again(info[name].pop("reread", []))
    if pages.get("bars.txt"):
        run("schwab", do_schwab, pages["bars.txt"], goal, pages.get("yahoo_gld.txt") or {})
    if pages.get("yahoo_gld.txt"):
        run("yahoo_gld", do_xcheck, pages["yahoo_gld.txt"], goal)
    fred, real, nominal = [pages.get(f) or {} for f in ("fred.csv", "tsy_real.csv", "tsy_nominal.csv")]
    if fred or real or nominal:
        run("yields", do_yields, fred, real, nominal, goal)
    for name in ("gc", "dxy"):
        if pages.get(f"yahoo_{name}.txt"):
            run(name, do_closes, name, pages[f"yahoo_{name}.txt"], goal)
    if pages.get("cftc.json"):
        save("cftc.json", pages["cftc.json"])
        info["cftc"] = pages["cftc.json"]
    save("plan.json", plan)
    asof = asof_date()
    if asof != goal:
        probs.insert(0, f"NO GLD BAR FOR {goal}. Everything below is for {asof}, the newest stored session")
    print("READ\n" + (lines(info) or "no new pages"))
    table, k = pins(asof)
    probs += k["problems"]
    if k.get("missing_sessions"):
        print(f"\nNo GLD bar for {', '.join(k['missing_sessions'])}: an unscheduled closure, or bars to fetch again.")
    print("\nPINNED TABLE\n" + table)
    if plan.get("edition") == "morning" and plan.get("market_open_today"):
        quote = pages.get("quote.csv")
        if quote and (abs(quote["previous_close"] - k["close"]) > 0.0049 or abs(quote["last"] / k["close"] - 1) > .15):
            probs.append(f"quote.csv doesn't fit the stored close, so the live GLD price is left out: {quote}")
            quote = None
        print("\nLIVE TABLE\n" + live_table(quote, info, asof))
    e, rows = engine(asof), update_outcomes()
    row = next((r for r in rows if r["s"] == asof), None)
    print("\nFORECAST: " + (f"already logged in the {row['ed']} edition and held; reprint it" if row else
                            f"not logged yet. These are the engine's own numbers. Tilt limit: {count(tilt_limit(rows), 'point')} either way"))
    print_call(row or new_call(asof, e), fields=False)
    print("\nTRACK RECORD\n" + do_grade()[1])
    print("\nPROBLEMS\n" + ("\n".join(f"- {p}" for p in probs) if probs else "none"))
    if again:
        print("\nREAD AGAIN, once. First compare your saved copy with the reply: if you mistyped it, correct the copy. "
              "If not, fetch the page as listed here and save it over the old file. Then run ingest again.")
        print_pages(again)
    sys.exit(1 if probs else 0)


# -- saving and loading ---------------------------------------------------------------------------------------------------

DOCS = {"gbr_cache/gld": "csv", "gbr_state/last": "facts", "gbr_cache/macro": "fred", "gbr_cache/forecasts": "rows"}


def cmd_unpack():
    """Take the stored documents from any mix of files and folders; each is known by a field only it has."""
    files = [p for p in pos() if os.path.isfile(p)] + [os.path.join(d, f) for p in pos() for d, _, fs in os.walk(p) for f in fs]
    docs, versions = {}, {}
    for f in files:
        raw = json.load(open(f))
        doc = raw.get("data", raw)
        path = next((k for k, field in DOCS.items() if field in doc), None)
        if path:
            docs[path], versions[path] = doc, raw.get("version")
    if len(docs) < len(DOCS):
        sys.exit(f"missing documents: {', '.join(k for k in DOCS if k not in docs)}")
    os.makedirs(D, exist_ok=True)
    os.makedirs(RAW, exist_ok=True)
    macro, state = docs["gbr_cache/macro"], docs["gbr_state/last"]
    open(f"{D}/gld.csv", "w").write(docs["gbr_cache/gld"]["csv"])
    for name in COLS:
        open(f"{D}/{name}.csv", "w").write(macro.get(name, "date\n"))
    save("log.json", docs["gbr_cache/forecasts"])
    save("state.json", state)
    save("checks.json", state.get("checks", {}))
    save("versions.json", versions)
    os.makedirs(f"{D}/stored", exist_ok=True)
    for name in ("gld.csv", *(f"{n}.csv" for n in COLS), "checks.json"):
        shutil.copy(f"{D}/{name}", f"{D}/stored/{name}")
    for name, t in [("gld", read_hist(D))] + [(n, read_tab(n)) for n in COLS]:
        print(f"{name}: {count(len(t), 'row')}, newest {max(t, default='none')}")
    print(f"forecasts logged: {len(load(f'{D}/log.json')['rows'])}")


def cmd_pack():
    out, stamp = os.path.abspath(opt("--out", "gb_out")), datetime.now(timezone.utc).isoformat(timespec="seconds")
    h = read_hist(D)
    h = {x: h[x] for x in sorted(h, reverse=True)[:320]}
    write_hist(D, h)
    gld = dict(asof=max(h), rows=len(h), saved_at=stamp, csv=open(f"{D}/gld.csv").read())
    plan, old, rows, asof = load(f"{D}/plan.json", {}), load(f"{D}/state.json", {}), update_outcomes(), asof_date()
    macro = dict(asof=asof, saved_at=stamp)
    for name in COLS:
        t = read_tab(name)
        write_tab(name, {x: t[x] for x in sorted(t, reverse=True)[:400]})
        macro[name] = open(f"{D}/{name}.csv").read()
    for r in rows[:-1]:  # the detail behind a call is only reprinted while it is the newest
        r.pop("parts", None), r.pop("flips", None)
    facts = old.get("facts", [])
    if opt("--facts") and os.path.exists(opt("--facts")):
        for line in open(opt("--facts")).read().splitlines():
            f = [x.strip() for x in line.split("|")]
            if len(f) == 3 and re.match(r"\d{4}-\d\d-\d\d$", f[0]) and not any(x["fact"] == f[1] for x in facts):
                facts.append(dict(date=f[0], fact=f[1][:300], source=f[2][:120]))
    cutoff = (date.fromisoformat(asof) - timedelta(75)).isoformat()
    facts = sorted((x for x in facts if x["date"] >= cutoff), key=lambda x: x["date"], reverse=True)[:40]
    row = next((r for r in rows if r["s"] == asof), None)
    two = lambda n: [x for x in series(read_tab(n), "close", asof)[-2:]]
    state = dict(session=asof, edition=f"{plan.get('edition')} {plan.get('now_et', '')[:10]}", saved_at=stamp, engine=VERSION,
                 gld=dict(date=asof, **h[asof]), gc=two("gc"), dxy=two("dxy"),
                 fred={s: [v["date"], v["value"]] for s, v in yield_figures(read_tab("fred"), asof).items()},
                 cftc=load(f"{D}/cftc.json") or old.get("cftc", {}), checks=load(f"{D}/checks.json", {}),
                 last_call=dict(date=plan.get("now_et", "")[:10], edition=plan.get("edition"), session=asof, sig=label(row["score"]),
                                score=row["score"], engine_score=row["engine"]) if row else old.get("last_call"), facts=facts)
    os.makedirs(out, exist_ok=True)
    writes, versions = [], load(f"{D}/versions.json", {})
    for path, doc in {"gbr_cache/gld": gld, "gbr_cache/macro": macro, "gbr_cache/forecasts": dict(rows=rows[-500:], saved_at=stamp), "gbr_state/last": state}.items():
        name = f"{out}/{path.replace('/', '_')}.json"
        json.dump(doc, open(name, "w"))
        writes.append(dict(op="set", path=path, file_path=name, ifVersion=versions.get(path)))
    print(json.dumps(writes, indent=1))
    if not row:
        print("WARNING: no forecast is logged for this session; run `call` first", file=sys.stderr)
        sys.exit(1)


def show(r):
    print(json.dumps(r, indent=1))
    sys.exit(1 if r.get("problems") else 0)


def cmd_pct():
    p, res = pos(), []
    for i in range(0, len(p) - 2, 3):
        name, now, prev = p[i], float(p[i + 1]), float(p[i + 2])
        res.append(dict(name=name, now=now, prev=prev, chg=round(now - prev, 4), chg_pct=round((now / prev - 1) * 100, 3)))
    gaps = [dict(pair=f"{a['name']} vs {b['name']}", gap_pp=round(a["chg_pct"] - b["chg_pct"], 3))
            for k, a in enumerate(res) for b in res[k + 1:]]
    show(dict(changes=res, gaps=gaps))


if __name__ == "__main__":
    {"unpack": cmd_unpack, "plan": cmd_plan, "ingest": cmd_ingest, "call": cmd_call, "pack": cmd_pack, "pct": cmd_pct,
     "grade": lambda: print(do_grade()[1]), "tech": lambda: show(do_tech(asof_date()))}[ARGS[0]]()
