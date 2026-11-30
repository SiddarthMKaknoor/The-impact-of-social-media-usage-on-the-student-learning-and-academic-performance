package org.educonnect.companion

import android.app.usage.UsageStatsManager
import android.content.Context
import android.app.AppOpsManager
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
import java.util.Calendar

@JsonClass(generateAdapter = true)
data class UsageSummary(
    val recorded_on: String,
    val package_name: String,
    val app_name: String,
    val category: String,
    val minutes: Int
)

@JsonClass(generateAdapter = true)
data class UsagePayload(val usage: List<UsageSummary>)

class SyncWorker(appContext: Context, params: WorkerParameters) :
    CoroutineWorker(appContext, params) {

    override suspend fun doWork(): Result {
        val prefs = applicationContext.getSharedPreferences("educonnect", Context.MODE_PRIVATE)
        if (prefs.getBoolean("tracking_paused", false)) return Result.success()
        val appOps = applicationContext.getSystemService(Context.APP_OPS_SERVICE) as AppOpsManager
        val usageMode = appOps.checkOpNoThrow(
            AppOpsManager.OPSTR_GET_USAGE_STATS,
            Process.myUid(),
            applicationContext.packageName
        )
        if (usageMode != AppOpsManager.MODE_ALLOWED) return Result.success()
        val baseUrl = prefs.getString("base_url", "") ?: ""
        val token = prefs.getString("api_token", "") ?: ""
        if (baseUrl.isBlank() || token.isBlank() || !baseUrl.startsWith("https://")) {
            return Result.success()
        }

        val calendar = Calendar.getInstance()
        val end = calendar.timeInMillis
        calendar.set(Calendar.HOUR_OF_DAY, 0)
        calendar.set(Calendar.MINUTE, 0)
        calendar.set(Calendar.SECOND, 0)
        val start = calendar.timeInMillis

        val usageManager = applicationContext.getSystemService(Context.USAGE_STATS_SERVICE) as UsageStatsManager
        val stats = usageManager.queryUsageStats(
            UsageStatsManager.INTERVAL_DAILY,
            start,
            end
        )
        val summaries = stats
            .filter { it.totalTimeInForeground > 0 }
            .map {
                val appName = try {
                    applicationContext.packageManager
                        .getApplicationLabel(applicationContext.packageManager.getApplicationInfo(it.packageName, 0))
                        .toString()
                } catch (_: Exception) {
                    it.packageName
                }
                UsageSummary(
                    recorded_on = java.time.LocalDate.now().toString(),
                    package_name = it.packageName,
                app_name = appName,
                    category = categorize(it.packageName),
                    minutes = (it.totalTimeInForeground / 60000).toInt().coerceAtLeast(1)
                )
            }

        if (summaries.isEmpty()) return Result.success()
        val moshi = Moshi.Builder().add(KotlinJsonAdapterFactory()).build()
        val json = moshi.adapter(UsagePayload::class.java).toJson(UsagePayload(summaries))
        val request = Request.Builder()
            .url("${baseUrl.trimEnd('/')}/api/screen-time/sync")
            .addHeader("Authorization", "Bearer $token")
            .post(json.toRequestBody("application/json".toMediaType()))
            .build()
        return try {
            OkHttpClient().newCall(request).execute().use {
                if (it.isSuccessful) Result.success() else Result.retry()
            }
        } catch (_: Exception) {
            Result.retry()
        }
    }

    private fun categorize(packageName: String): String = when {
        packageName.contains("youtube") || packageName.contains("instagram") ||
            packageName.contains("facebook") || packageName.contains("tiktok") -> "social_media"
        packageName.contains("netflix") || packageName.contains("spotify") ||
            packageName.contains("games") -> "entertainment"
        packageName.contains("study") || packageName.contains("learn") ||
            packageName.contains("course") || packageName.contains("docs") -> "educational"
        packageName.contains("office") || packageName.contains("calendar") ||
            packageName.contains("drive") -> "productivity"
        else -> "other"
    }
}
