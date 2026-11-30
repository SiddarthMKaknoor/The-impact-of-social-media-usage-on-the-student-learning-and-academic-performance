package org.educonnect.companion

import android.app.AppOpsManager
import android.app.usage.UsageStats
import android.app.usage.UsageStatsManager
import android.content.Context
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.os.Build
import android.os.Process
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.squareup.moshi.JsonClass
import com.squareup.moshi.Moshi
import com.squareup.moshi.kotlin.reflect.KotlinJsonAdapterFactory
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.util.UUID
import java.util.concurrent.TimeUnit

@JsonClass(generateAdapter = true)
data class UsageSummary(
    val recorded_on: String,
    val package_name: String,
    val app_name: String,
    val category: String,
    val minutes: Int
)

@JsonClass(generateAdapter = true)
data class UsagePayload(
    val device_id: String,
    val device_name: String,
    val usage: List<UsageSummary>
)

class SyncWorker(appContext: Context, params: WorkerParameters) :
    CoroutineWorker(appContext, params) {

    override suspend fun doWork(): Result {
        val prefs = CompanionPreferences.get(applicationContext)
        if (prefs.getBoolean("tracking_paused", false)) {
            prefs.edit().putString("last_sync_status", "Tracking paused").apply()
            return Result.success()
        }
        if (!hasUsagePermission()) {
            prefs.edit().putString("last_sync_status", "Usage Access permission required").apply()
            return Result.success()
        }

        val baseUrl = prefs.getString("base_url", "")?.trimEnd('/') ?: ""
        val token = prefs.getString("api_token", "") ?: ""
        if (!baseUrl.startsWith("https://") || token.isBlank()) {
            prefs.edit().putString("last_sync_status", "Configure an HTTPS server and API token").apply()
            return Result.success()
        }

        val deviceId = prefs.getString("device_id", null) ?: UUID.randomUUID().toString().also {
            prefs.edit().putString("device_id", it).apply()
        }
        val summaries = try {
            collectDailyUsage()
        } catch (_: SecurityException) {
            prefs.edit().putString("last_sync_status", "Usage Access permission required").apply()
            return Result.success()
        }
        val batches: List<List<UsageSummary>> =
            if (summaries.isEmpty()) listOf(emptyList()) else summaries.chunked(500)
        val moshi = Moshi.Builder().add(KotlinJsonAdapterFactory()).build()
        val adapter = moshi.adapter(UsagePayload::class.java)
        val client = OkHttpClient.Builder()
            .connectTimeout(20, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .writeTimeout(30, TimeUnit.SECONDS)
            .build()

        return try {
            for (batch in batches) {
                val json = adapter.toJson(
                    UsagePayload(
                        device_id = deviceId,
                        device_name = Build.MODEL.take(120),
                        usage = batch
                    )
                )
                val request = Request.Builder()
                    .url("$baseUrl/api/screen-time/sync")
                    .addHeader("Authorization", "Bearer $token")
                    .post(json.toRequestBody("application/json".toMediaType()))
                    .build()
                client.newCall(request).execute().use { response ->
                    if (!response.isSuccessful) {
                        val status = "Sync rejected by server (${response.code})"
                        prefs.edit().putString("last_sync_status", status).apply()
                        return if (response.code >= 500 || response.code == 429) {
                            Result.retry()
                        } else {
                            Result.failure()
                        }
                    }
                }
            }
            prefs.edit()
                .putLong("last_sync_at", System.currentTimeMillis())
                .putInt("last_sync_count", summaries.size)
                .putString("last_sync_status", "Synced successfully")
                .apply()
            Result.success()
        } catch (error: IOException) {
            prefs.edit().putString("last_sync_status", "Network unavailable; sync will retry").apply()
            Result.retry()
        }
    }

    private fun hasUsagePermission(): Boolean {
        val appOps = applicationContext.getSystemService(Context.APP_OPS_SERVICE) as AppOpsManager
        val mode = appOps.checkOpNoThrow(
            AppOpsManager.OPSTR_GET_USAGE_STATS,
            Process.myUid(),
            applicationContext.packageName
        )
        return mode == AppOpsManager.MODE_ALLOWED
    }

    private fun collectDailyUsage(): List<UsageSummary> {
        val zone = ZoneId.systemDefault()
        val today = LocalDate.now(zone)
        val start = today.minusDays(29).atStartOfDay(zone).toInstant().toEpochMilli()
        val end = System.currentTimeMillis()
        val usageManager = applicationContext.getSystemService(Context.USAGE_STATS_SERVICE) as UsageStatsManager
        val stats = usageManager.queryUsageStats(
            UsageStatsManager.INTERVAL_DAILY,
            start,
            end
        ) ?: emptyList()

        val grouped = stats
            .filter { it.packageName != applicationContext.packageName && it.totalTimeInForeground > 0 }
            .groupBy { stat ->
                val day = Instant.ofEpochMilli(stat.beginTimeStamp).atZone(zone).toLocalDate()
                day to stat.packageName
            }

        return grouped.mapNotNull { (key, appStats) ->
            val minutes = appStats.sumOf { it.totalTimeInForeground } / 60_000
            if (minutes <= 0) return@mapNotNull null
            val packageName = key.second
            val appInfo = try {
                applicationContext.packageManager.getApplicationInfo(packageName, 0)
            } catch (_: PackageManager.NameNotFoundException) {
                null
            }
            val appName = appInfo?.let {
                applicationContext.packageManager.getApplicationLabel(it).toString()
            } ?: packageName
            UsageSummary(
                recorded_on = key.first.toString(),
                package_name = packageName,
                app_name = appName.take(120),
                category = categorize(packageName, appName, appInfo),
                minutes = minutes.coerceAtMost(1440).toInt()
            )
        }.sortedWith(compareBy(UsageSummary::recorded_on, UsageSummary::package_name))
    }

    private fun categorize(
        packageName: String,
        appName: String,
        appInfo: ApplicationInfo?
    ): String {
        val identity = "$packageName $appName".lowercase()
        return when {
            listOf("instagram", "whatsapp", "facebook", "snapchat", "tiktok", "discord")
                .any { identity.contains(it) } -> "social_media"
            appInfo?.category == ApplicationInfo.CATEGORY_GAME ||
                listOf("freefire", "free fire", "battleground", "pubg", "bgmi", "clash")
                    .any { identity.contains(it) } -> "gaming"
            listOf("khan academy", "coursera", "duolingo", "byju", "classroom", "educonnect")
                .any { identity.contains(it) } -> "educational"
            listOf("youtube", "netflix", "spotify", "prime video", "disney")
                .any { identity.contains(it) } -> "entertainment"
            listOf("office", "calendar", "drive", "docs", "notion")
                .any { identity.contains(it) } -> "productivity"
            else -> "other"
        }
    }
}
