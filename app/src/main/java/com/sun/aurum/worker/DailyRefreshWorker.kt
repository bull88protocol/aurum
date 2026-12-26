package com.sun.aurum.worker

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.work.*
import com.sun.aurum.MainActivity
import com.sun.aurum.MainViewModel
import com.sun.aurum.R
import com.sun.aurum.data.DataRepository
import com.sun.aurum.data.GoogleAuthManager
import com.sun.aurum.data.SecurePrefs
import com.sun.aurum.domain.MarketCalendar
import com.sun.aurum.model.SymbolState
import com.sun.aurum.model.withBrief
import com.sun.aurum.network.FredFeedClient
import com.sun.aurum.report.GoldReportContent
import com.sun.aurum.report.GoldReportPdf
import com.sun.aurum.report.ReportActionActivity
import java.io.File
import java.text.SimpleDateFormat
import java.util.*
import java.util.concurrent.TimeUnit

class DailyRefreshWorker(ctx: Context, params: WorkerParameters) : CoroutineWorker(ctx, params) {

    override suspend fun doWork(): Result {
        if (isEarly(System.currentTimeMillis())) {
            schedule(applicationContext, replace = true)
            return Result.success()
        }
        val prefs      = SecurePrefs(applicationContext)
        val googleAuth = GoogleAuthManager(applicationContext)
        val repo       = DataRepository(applicationContext)

        val states = mutableMapOf<String, SymbolState>()
        val accessToken    = googleAuth.getAccessToken()
        // Fetched here rather than left to DataRepository because the PDF needs to know whether a
        // feed was available at all (see hasFredKey below). A user's own key still comes first —
        // a fetch now has the latest print; the feed only fills in where that comes back empty.
        val fredFeed       = FredFeedClient().fetch()
        val updatedSheetId = repo.fetchAll(
            symbols      = MainViewModel.SYMBOLS,
            accessToken  = accessToken,
            sheetId      = prefs.googleSheetId.ifBlank { null },
            fredKey      = prefs.fredApiKey,
            fredFeed     = fredFeed,
        ) { state -> states[state.symbol] = state }

        if (updatedSheetId != null && updatedSheetId != prefs.googleSheetId) {
            prefs.googleSheetId = updatedSheetId
        }

        // The brief, which the interactive app now loads on its own job, has to be fetched
        // explicitly here — the report has to carry one. Unlike the app this waits for both
        // stages: nothing is on screen, and a report is worth the extra minute. The hosted feed
        // means the PDF has a brief even for users with no Gemini key of their own, which is the
        // same reason the report reads the hosted FRED feed.
        val gold = GoldReportContent.GOLD
        var brief = repo.loadBrief(gold)
        if (prefs.geminiApiKey.isNotBlank() && brief?.ownKeyFresh != true) {
            brief = repo.refreshBriefWithOwnKey(gold, prefs.geminiApiKey, states[gold]) ?: brief
        }
        states[gold] = (states[gold] ?: SymbolState(gold)).withBrief(
            brief        = brief?.result,
            fromFeed     = brief?.fromFeed == true,
            generatedUtc = brief?.generatedUtc,
        )
        repo.saveCache(states)

        // The whole point of this run: turn the day's fetch into a PDF now, while the data is
        // in hand, so tapping the notification opens a finished report instead of relaunching the
        // app and refetching everything.
        val report = GoldReportPdf.generate(
            context      = applicationContext,
            states       = states,
            // With the feed in hand, a missing FRED component is a load failure, not a missing key.
            hasFredKey   = prefs.fredApiKey.isNotBlank() || !fredFeed.isNullOrEmpty(),
            // With the hosted brief in hand, a missing brief is a load failure, not a missing
            // key — the same rule as hasFredKey above.
            hasGeminiKey = prefs.geminiApiKey.isNotBlank() || brief != null,
        )
        showNotification(report, states[GoldReportContent.GOLD])
        schedule(applicationContext, replace = true) // queue the next trading day's report
        return Result.success()
    }

    /**
     * Posts the daily notification. When the report was generated, the tap opens the PDF directly
     * and the actions save or share it — no app launch, no refetch. If generation failed there is
     * nothing to hand over, so it falls back to the old behaviour of opening the app.
     */
    private fun showNotification(report: File?, gold: SymbolState?) {
        val ctx = applicationContext
        val nm = ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, "Daily Gold Report", NotificationManager.IMPORTANCE_DEFAULT)
        )

        val builder = NotificationCompat.Builder(ctx, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(GoldReportContent.notificationTitle(System.currentTimeMillis()))
            .setAutoCancel(true)

        if (report == null) {
            builder.setContentText("Today's Gold Index and market brief are ready — tap to view")
                .setContentIntent(openAppIntent(ctx))
        } else {
            builder.setContentText(GoldReportContent.notificationSummary(gold))
                .setStyle(NotificationCompat.BigTextStyle().bigText(GoldReportContent.notificationBigText(gold)))
                .setContentIntent(reportIntent(ctx, report, ReportActionActivity.ACTION_OPEN, RC_OPEN))
                .addAction(0, "Save PDF", reportIntent(ctx, report, ReportActionActivity.ACTION_SAVE, RC_SAVE))
                .addAction(0, "Share", reportIntent(ctx, report, ReportActionActivity.ACTION_SHARE, RC_SHARE))
        }
        nm.notify(1, builder.build())
    }

    private fun reportIntent(ctx: Context, report: File, action: String, requestCode: Int) =
        PendingIntent.getActivity(
            ctx, requestCode,
            ReportActionActivity.intent(ctx, report, action),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

    private fun openAppIntent(ctx: Context) = PendingIntent.getActivity(
        ctx, RC_APP,
        Intent(ctx, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK
        },
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    companion object {
        const val CHANNEL_ID = "aurum_daily"
        // Opaque unique-work key — deliberately NOT renamed when the send time moved from 9 AM to
        // 6 PM (v2.5.0) and to 8 PM (v2.10.0). Renaming it would leave the old work enqueued on
        // upgraded installs while a second one was added under the new name, i.e. two reports a day.
        const val WORK_NAME  = "aurum_9am_refresh"

        /**
         * 8 PM ET. The report is about the session that just closed, and 8 PM is the first full hour
         * at which every input is out all year round: GLD's daily bar sets at the 4 PM equity close,
         * the Fed's H.15 (DGS2 / DFII10 / T10YIE) posts at 4:15 PM and takes a while to reach FRED,
         * and the evening desk brief reaches its feed at 23:45 UTC, which is 6:45 PM ET in winter and
         * 7:45 PM in summer. At 6 PM, the send time from v2.5.0 to v2.9.2, that brief wasn't written
         * yet, so the PDF carried the morning's analysis. Before that, a 9 AM send carried an index
         * that was a full day stale.
         */
        private const val SEND_HOUR_ET = 20

        // Distinct request codes so the day's PendingIntents stay distinct from one another, and
        // FLAG_UPDATE_CURRENT so each day's notification points at that day's file.
        private const val RC_APP   = 0
        private const val RC_OPEN  = 1
        private const val RC_SAVE  = 2
        private const val RC_SHARE = 3

        /**
         * 8 PM ET on the next trading day at or after [nowMs]. Kept pure — and separate from [schedule] —
         * so the weekend and holiday roll and the ET/DST arithmetic are unit-testable without WorkManager.
         */
        internal fun nextSendTimeMs(nowMs: Long): Long {
            val zone = TimeZone.getTimeZone("America/New_York")
            val now = Calendar.getInstance(zone).apply { timeInMillis = nowMs }
            return Calendar.getInstance(zone).apply {
                timeInMillis = nowMs
                set(Calendar.HOUR_OF_DAY, SEND_HOUR_ET); set(Calendar.MINUTE, 0)
                set(Calendar.SECOND, 0);                 set(Calendar.MILLISECOND, 0)
                if (before(now)) add(Calendar.DAY_OF_YEAR, 1)
                // A weekend or an exchange holiday closes no US session, so a send would just repeat
                // the previous report under a new date. Roll forward to the next trading day.
                val isoDate = SimpleDateFormat("yyyy-MM-dd", Locale.US).apply { timeZone = zone }
                while (!MarketCalendar.isSession(isoDate.format(time))) add(Calendar.DAY_OF_YEAR, 1)
            }.timeInMillis
        }

        /**
         * True in the two hours before a send. Only a run queued by an older version (6 PM), or one
         * held up since the evening before, comes then. Tonight's report is about to replace it, so
         * it waits instead of sending two in one evening.
         */
        internal fun isEarly(nowMs: Long): Boolean =
            nextSendTimeMs(nowMs) - nowMs in 1..TimeUnit.HOURS.toMillis(2)

        /**
         * Queues the next report. By default a report that is already queued stays: Android can start
         * the 8 PM run a minute or more late, and replacing it when the app opens in that gap would
         * cancel tonight's report. Only the worker passes [replace], since its own run is the queued one.
         */
        fun schedule(context: Context, replace: Boolean = false) {
            val now = System.currentTimeMillis()
            WorkManager.getInstance(context).enqueueUniqueWork(
                WORK_NAME, if (replace) ExistingWorkPolicy.REPLACE else ExistingWorkPolicy.KEEP,
                OneTimeWorkRequestBuilder<DailyRefreshWorker>()
                    .setInitialDelay(nextSendTimeMs(now) - now, TimeUnit.MILLISECONDS)
                    .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                    .addTag(WORK_NAME)
                    .build()
            )
        }

        fun cancel(context: Context) = WorkManager.getInstance(context).cancelUniqueWork(WORK_NAME)
    }
}
