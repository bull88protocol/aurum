# The feeds — AWS Lambda

Both hosted feeds run here. The GitHub workflows survive as manual `workflow_dispatch` escape
hatches with no schedules.

| | function | schedule (UTC) | publishes to |
|---|---|---|---|
| AI brief | `aurum-brief-feed` | 06:45 / 14:45 / 23:45 daily | `brief-data` |
| FRED | `aurum-fred-feed` | 12:25 / 20:25 / 21:25 / 22:25 / 23:25 weekdays | `fred-data` |

    ./aws/deploy.sh brief
    ./aws/deploy.sh fred

One script for both: they differ in four lines of config and share ninety of deployment, and a
duplicated deploy script is how one of two quietly stops matching the other.

## Why neither runs on GitHub any more

GitHub's scheduler does not deliver. Measured on this repo across two cron layouts — bunched every
20 minutes, then spread hourly — it fires roughly two of the day's slots, hours late. On
2026-09-28 the FRED workflow ran once, at 19:44 UTC, and missed 20:15, 21:15 and 22:15 entirely.

That is not cosmetic. That same day the published FRED feed was **two business days behind
Treasury's own numbers**, so every install's Gold Index was scoring stale yields while the app
looked perfectly healthy. The brief feed moved off GitHub on 2026-09-24 for the same reason; FRED
followed on 2026-09-28 once the cost of staying was measurable.

Running FRED often is affordable in a way it was not on GitHub: its series are daily, a run that
finds nothing new publishes nothing, and each invocation is three API calls against a limit of
about 120 a minute. Hence five weekday slots rather than one or two.

## Why this is not just the GitHub Action

GitHub's shared scheduler gives this repo about **two dispatches a day**, clustered near 17:00 and
22:50 UTC, with consistent **15-18 hour overnight gaps**. Measured 2026-09-17..24 on `fred-feed.yml`:

| gap | |
|---|---|
| 09-18 00:50 → 16:34 | 15.7h |
| 09-21 23:14 → 09-22 17:04 | 17.8h |
| 09-22 22:54 → 09-23 17:17 | 18.4h |

And a newly added hourly workflow (`brief-feed.yml`, added 04:10 UTC on 09-24) received **zero**
dispatches in six hours across two cron variants, while `fred-feed.yml` kept getting its two. An
hourly brief is not something that scheduler will deliver. EventBridge fires on time.

The generator is unchanged and shared: this packages `.github/brief-feed/build_brief.py` verbatim,
so there is one prompt, one validator and one output shape no matter which side runs. The publish
is the same single-orphan-commit force-push to `brief-data`, done through the Git Data API because
Lambda has no git. The app cannot tell which one wrote a given brief.

## What you need first

1. **An AWS account** and the CLI logged in: `aws configure`. Any region; `us-east-1` is the default.
2. **A GitHub fine-grained PAT** — github.com → Settings → Developer settings → Personal access
   tokens → Fine-grained tokens:
   - Resource owner: `bull88protocol`, repository access: **only `aurum`**
   - Repository permissions: **Contents: Read and write**. Nothing else.
   - Expiry: set a reminder — the feed stops silently when it lapses (see Watch below).
3. **The Gemini key**, the same one in the repo secret.

## Deploy

```bash
export GEMINI_API_KEY=...
export GITHUB_TOKEN=github_pat_...
./aws/deploy.sh brief
```

Idempotent — run it again for a code change or to move the schedule
(`SCHEDULE="cron(17 * * * ? *)" ./aws/deploy.sh brief`).

Then test, bypassing the 400-minute guard:

```bash
aws lambda invoke --function-name aurum-brief-feed \
  --payload '{"force":true}' --cli-binary-format raw-in-base64-out /dev/stdout
git fetch origin brief-data && git show FETCH_HEAD:brief_daily.json | python3 -m json.tool | head -20
```

## How a run decides what to publish

Every run does the same three things in this order, and the order matters.

1. **RSS** — three Google News queries, ~190 deduped headlines. Free, no key.
2. **Look for the desk brief** — today's, or the newest that still covers the current
   session. Done *before* the Gemini call so a Gemini outage has something to fall back on.
3. **Gemini** — picks five headlines by index and writes their summaries. When no desk brief
   applies it also writes the analysis, explaining a signal and score that `gb.py` has computed.

That yields three outcomes, and `analysis_source` in the published feed always says which:

| | `analysis_source` | analysis from | news |
|---|---|---|---|
| normal, report applies | `deep-research` | the report | RSS + Gemini summaries |
| normal, no report | `rss` | Gemini | RSS + Gemini summaries |
| Gemini down, report applies | `deep-research-only` | the report | RSS headlines, **no summaries** |
| Gemini down, no report | — | nothing published; last good feed stays | |

The third row exists because losing the whole feed to a Gemini outage is disproportionate when a
report already holds the entire analysis — Gemini was only needed to summarise headlines. Google
News `<description>` was checked as a substitute and is just the headline and publisher repeated,
so the summaries are simply omitted. The shipped app renders an empty summary as an empty view,
so this needs no release.

## Where the analysis comes from

**The desk brief.** A Claude scheduled task writes `Gold Brief <date>` to a link-shared Drive folder at about 9:10 AM
and 6:15 PM ET, every day. Code (`brief-feed/gb.py`) makes its numbers, tables and forecast; the writer explains them.
The feed takes the newest brief in the folder (`DEEP_RESEARCH_FOLDER_ID`) as long as its `lsl` is the last closed session.
The code still says "deep research", after the Gemini reports the task replaced.

**Its inputs.** The task's shell can't reach the data sites, so the writer copies every page by hand, about 300 numbers on a
weekday evening, and now and then mistypes one. `gb.py` therefore checks each page against itself, the stored values and a
second source, asks for a second look at anything odd, and starts every check again from the stored data, so a corrected page
replaces the mistyped one. In a replay of two months of runs with 1,097 random typing slips, 31 got through (198 of 1,098 with
the checks before December 26). Nearly all of those were 1-3 bp on the newest yield or a few cents on the live price, and
every corrected page gave exactly the right result.

**The score.** The feed packages the same `gb.py`. When no desk brief applies, it computes the signal and score from
Yahoo's GLD history and the FRED feed, and Gemini may not change them. It can be a point off the brief's, which has
Treasury's yields a day earlier. If the inputs are missing or stale, Gemini chooses the score, as it did before.

**The schedule is in UTC and the task is in ET,** so each slot has to fall after the brief in both summer and winter:
01:45 / 09:45 / 18:45 ET in winter, one hour later in summer.

**When you change `gb.py`:**

1. Run `python3 aws/brief-feed/test_gb.py` and `python3 .github/brief-feed/test_build_brief.py`.
2. Deploy the feed.
3. Store the new file and its md5 in the brief's own database (`gbr_config/engine`). The task runs that copy, not this one.
4. If the score's formula changed, change `GoldIndexEngine.kt` with it. The app, the brief and the feed must agree. Also add a dated
   fact about it to `gbr_state/last`, or the next brief will explain the step in the score as market news.

**The task's instructions aren't in this repo,** because they hold the address and key of a private price service and the
repo is public.

## Older ways to feed in a report

Set `DEEP_RESEARCH_DOC_ID` and the day's Deep Research report supplies the **analysis** while the
RSS pass keeps supplying the **headlines**.

It is a merge and not a replacement, for a concrete reason: the app's News tab and the PDF's news
section both render `brief.news`, and `deep_research_prompt.txt` bans the model from writing URLs,
so a Deep Research report always has `news: []`. Dropping it in whole would empty both.

`sig`, `score`, `desc`, `yr`, `to` and `kf` come from the report; `news` stays from RSS. The
published feed records which it used in `analysis_source`.

**Setup** — no OAuth, no service account, no new Lambda dependencies:

1. Make **one** Google Doc and keep reusing it. Name it whatever you like; only the ID matters.
2. Share → General access → **Anyone with the link → Viewer**. That is what makes the
   credential-free plain-text export work. It also means anyone with the link can read it, so
   nothing private goes in that doc.
3. Each day, paste **the whole report** into it — prose and the fenced JSON block. The JSON is
   what the feed reads; the prose is for you. **Append or replace, either works**: the extractor
   scans every schema-1 block in the doc and takes the one with the newest `as_of_utc`.
4. ID from the URL: `docs.google.com/document/d/`**`<ID>`**`/edit`
5. Check it before deploying — this fetches the doc exactly the way the Lambda will:
   ```bash
   python3 aws/brief-feed/check_doc.py <ID>
   ```
6. `DEEP_RESEARCH_DOC_ID=<ID> GEMINI_API_KEY=… GITHUB_TOKEN=… ./aws/deploy.sh brief`

### Making it hands-off

If the scheduled Gemini action writes a new doc each day — `gold_report_09272026` and so on —
nothing above has to change. **`sync_latest_report.gs`** (this directory) is an Apps Script that
finds the newest doc matching that prefix and copies its text into the one fixed inbox doc the
Lambda already reads.

The search has to happen somewhere, and doing it in Apps Script rather than in Lambda is the whole
point: finding a doc by name needs the Drive API, which needs OAuth and a client library — exactly
the two things the plain-text export route avoids. Inside Google, Drive access is free and already
authenticated as you, so no credential leaves Google and the AWS side is untouched.

    Gemini (~16:00 ET)  ->  gold_report_<date>
    Apps Script (~16:30 ET)  ->  copies newest into the inbox doc
    Lambda (17:17 ET)  ->  reads the inbox doc, merges, publishes
    App report (18:00 ET, 20:00 from app v2.10.0)  ->  reads the merged feed

**The inbox doc id never changes.** That is what the script buys: drop a new `gold_report_<date>`
into the folder each day and nothing downstream is touched — no doc id to update, no redeploy.

**The source folder needs no sharing.** The script runs as you and already has access to your own
Drive. Only the inbox doc is link-shared, and it holds the same report the app publishes anyway.

Three details worth knowing. It picks the newest by Drive's **creation time**, not by the date in
the filename, because a mistyped name would win or lose silently where a timestamp cannot be wrong.
It refuses to copy a doc with no JSON block, so a failed Deep Research run leaves the inbox intact
rather than blanking it. And it looks at **every** file with the prefix, not only native Docs, so an
uploaded `.docx` is reported by name and MIME type rather than skipped in silence — Apps Script
cannot read one without converting it, and the fix is to let Gemini write a Doc directly.

`DEEP_RESEARCH_DOC_ID` also accepts a full URL, so if you would rather have Apps Script serve the
report from a web app than copy it into a doc, that works with no code change.

**When the doc is ignored**, each logging a line and falling back to the RSS brief rather than
failing: the doc is unreachable or not shared; it has no schema-1 JSON block; its `as_of_utc` is
more than 24 hours old; or its `lsl` names a different session than the run is covering. That last
check is the one that matters — a report written Sunday evening is still right on Monday morning
and wrong by Monday evening, and the session label says so exactly where an age in hours only
approximates it.

**Timing.** Deep Research at ~16:00 ET → the doc → the 17:17 ET feed run merges and publishes →
the app's evening report reads the merged feed. The 01:17 and 09:17 runs will reuse the same report
while it still covers the current session, then fall back on their own.

## Cost

Free, and not marginally. 24 invocations a day at ~60s and 256 MB is ~730 requests and ~11,000
GB-seconds a month, against an always-free tier of 1M requests and 400,000 GB-seconds. The Gemini
grounded calls are the real cost and they are capped by `MIN_AGE_MINUTES` (50) in `build_brief.py`
at ~24/day, exactly as before — moving the trigger changed the timing, not the spend.

## Key handling

Both keys are Lambda environment variables, encrypted at rest with an AWS-managed key. That means
anyone with `lambda:GetFunctionConfiguration` on the account can read them, so this is only
appropriate because it is a single-owner account. Secrets Manager would scope it properly at
$0.40/secret/month; if the account ever gains other users, move them.

Neither key ever reaches a URL: Gemini's travels in the `x-goog-api-key` header, GitHub's in
`Authorization`. `github_publish.py` deliberately strips the URL out of error messages for that
reason. Nothing is logged but the generated timestamp, the signal and the commit sha.

## Failure behaviour

A failure raises, so the invocation is recorded as an error and **nothing is published** — the last
good brief stays up until the app ages it out (`BriefFeedClient.MAX_STALE_HOURS`). Causes worth
knowing apart: a bad or quota-limited Gemini key, a brief that fails validation (missing prose,
fewer than two news items, a news item with no URL), and an expired GitHub PAT.

```bash
aws logs tail /aws/lambda/aurum-brief-feed --follow
```

## Watch

- **The PAT expiry.** This is the likeliest silent failure, and it happened: the first token took
  GitHub's 30-day default and both feeds failed every run from 2026-10-24 to 2026-11-05. The
  current one expires **2027-02-04**. Swap it with
  `GITHUB_TOKEN=github_pat_... ./aws/rotate_token.sh` — it checks the token can *write* first
  (the repo is public, so a read-only token reads fine), keeps the other env vars, and forces a
  run of each feed.
- **CloudWatch alarms on Errors** — `ALERT_EMAIL=... ./aws/alarms.sh` (set up 2026-11-05). One
  SNS topic, `aurum-feed-alerts`, and an alarm per feed: brief at 2 failed runs in 24h, FRED at
  3. A Gemini outage fails a run only when no Deep Research report applies (otherwise the report
  publishes alone), so one failure is noise and two in a day is not. Each alarm also emails on
  recovery, up to 24h after the fix while the old failures age out of the window.
- The GitHub workflow still exists with `workflow_dispatch` only. If Lambda is ever down, running
  it by hand publishes exactly the same thing.
