# Aurum88 Protocol v2.10.0 — Release Notes

**Status: built and signed 2026-12-25, not uploaded.** Google Play still has v2.9.2 / versionCode 19.

    AAB    app/build/outputs/bundle/release/app-release.aab   (4.4 MB)
    sha256 6c45653ca9df2f11cf3c91033c134a150c2693d921f6ad1df13ee62d46c54f79
    signed with the upload key: SHA-1 51:24:2A:9E:A3:91:20:55:8A:38:86:1A:20:DF:6F:BD:2A:C4:B8:F3
    manifest verified: com.sun.aurum, versionCode 20, versionName 2.10.0, targetSdk 36, not debuggable

**Not the debug key.** That one is `84:F3:B9:70:…`, and Play refuses it. To check any bundle yourself:

```bash
keytool -printcert -jarfile app/build/outputs/bundle/release/app-release.aab | grep SHA1
```

The checksum belongs to this exact file. If anything is rebuilt, check the new file and replace the checksum above.

## Upload

1. Play Console → Aurum88 Protocol → Test and release → Testing → **Internal testing** → Create new release. Upload the `.aab`
   (not an `.apk`) and paste the text below.
2. Update the app from Play on a phone. Look at the Forward Signal card (Gold tab, scroll down) and run "Today's Report (PDF)"
   from the menu.
3. **Promote** that release to Production. It is the same file, so there is no second upload.
4. Optional: replace the store pictures with the six in `store/screenshots/`.

Step 1 goes through internal testing because a build signed with the upload key can't be installed over the Play version on a
phone. Uploading straight to Production also works; it only skips the look on a real phone.

## What's new (376 characters, limit 500)

```
• New Forward Signal: the price trend now leads. Tested on 50 years of gold prices. It shows the chance of a higher GLD price in 3 months and a likely price range.
• The daily PDF report now comes at 8 PM ET, so it includes that evening's brief. No report on market holidays.
• If you use your own Gemini key, the brief now explains the app's score instead of picking its own.
```

## What changed

- **Forward Signal v3.** 0.55 price trend, 0.20 Fed cycle, 0.15 real-yield direction, 0.10 real-yield level. The card and the PDF
  also show the 3-month chance of a higher close and an 80% price range. Tests and limits: `research/FORWARD_V3_2026-12-25.md`.
- **The report moved from 6 PM to 8 PM ET.** The evening desk brief reaches the feed at 18:45 ET in winter and 19:45 in summer, so
  a 6 PM report carried the morning's analysis or none.
- **No report on exchange holidays** (`MarketCalendar`, the same rules as the desk brief's engine).
- **Opening the app no longer cancels a report that is due.** Android can start the 8 PM run a little late. Up to 2.9.2, opening the
  app in that gap replaced the run with the next day's, and that evening's report never came.
- **Updating doesn't send two reports.** 2.9.2 leaves a 6 PM run in the queue. The new version lets it pass and waits for 8 PM.
- **A user's own Gemini key** now explains the app's signal and score. Before, the model chose its own.
- **Saved data from before an update is dropped,** so the first screen after the update never shows the old score.
- **Two wrong sentences in the PDF.** It called the brief "Gemini's read", which it usually isn't, and said the data came "from your
  own data keys", which most users don't have. The clear-cache question had the same mistake.

## Checked

105 unit tests pass. The release build itself, shrunk and signed, ran on an Android 16 virtual phone without a crash:

| What | Result |
|---|---|
| All four tabs, light and dark | right, with no API keys |
| App installed from the bundle's own pieces, as Play does it | starts and sends its report |
| 8 PM report firing by itself | sent 33 seconds after 8:00 PM; the next one queued for the next evening |
| App opened just after 8 PM, before the report started | report sent at 8:00:09 (the same steps on 2.9.2 lose it) |
| Update from 2.9.2 with its 6 PM run still queued | nothing at 6 PM, moved to 8 PM; same if the app is opened in between |
| Weekend | on Friday evening the next report is queued for Monday, 8 PM ET |
| PDF | four pages; the new forward section and the corrected sentences read right |

## Not checked

- A real phone. Step 2 above covers it.
- A live call with a user's own Gemini key. That the app's score wins is covered by a unit test only.
- Google Sign-In, which only works in the version Play signs.

## After it is live

- Mark it live in `CLAUDE.md`.
- The first 8 PM report should carry the brief written that evening ("… SESSION" names the day that just closed).
- Look at Play vitals after a few days, ANR rate first.
