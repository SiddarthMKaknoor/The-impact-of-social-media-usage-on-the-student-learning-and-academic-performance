package org.educonnect.companion

import android.app.AppOpsManager
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.Process
import android.provider.Settings
import android.text.InputType
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import java.text.DateFormat
import java.util.Date
import java.util.concurrent.TimeUnit

class MainActivity : AppCompatActivity() {
    private lateinit var status: TextView
    private lateinit var baseUrl: EditText
    private lateinit var apiToken: EditText
    private lateinit var pauseButton: Button

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val prefs = CompanionPreferences.get(this)
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 48, 48, 48)
        }
        status = TextView(this)
        val explanation = TextView(this).apply {
            text = "EduConnect reads aggregate daily app foreground time through Android Usage Access. Sync runs periodically, not in real time. No messages or browsing content are collected."
            textSize = 15f
            setPadding(0, 0, 0, 24)
        }
        baseUrl = EditText(this).apply {
            hint = "EduConnect HTTPS server URL"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            setText(prefs.getString("base_url", ""))
        }
        apiToken = EditText(this).apply {
            hint = "Student API bearer token"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            setText(prefs.getString("api_token", ""))
        }
        val openSettings = Button(this).apply {
            text = "Open Android Usage Access settings"
            setOnClickListener {
                startActivity(Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS))
            }
        }
        val save = Button(this).apply {
            text = "Save server and account"
            setOnClickListener {
                val url = baseUrl.text.toString().trim().trimEnd('/')
                val token = apiToken.text.toString().trim()
                if (!url.startsWith("https://") || token.isBlank()) {
                    status.text = "Enter an HTTPS server URL and a student API token."
                    return@setOnClickListener
                }
                prefs.edit()
                    .putString("base_url", url)
                    .putString("api_token", token)
                    .apply()
                status.text = "Server and account saved securely."
                refreshTracking()
            }
        }
        val syncNow = Button(this).apply {
            text = "Sync usage now"
            setOnClickListener {
                if (!isConfigured()) {
                    status.text = "Save the HTTPS server URL and API token first."
                } else if (!hasUsagePermission()) {
                    status.text = "Grant Android Usage Access before syncing."
                } else if (isPaused()) {
                    status.text = "Resume tracking before syncing."
                } else {
                    val request = OneTimeWorkRequestBuilder<SyncWorker>()
                        .setConstraints(networkConstraints())
                        .build()
                    WorkManager.getInstance(this@MainActivity).enqueueUniqueWork(
                        "educonnect_usage_sync_now",
                        ExistingWorkPolicy.REPLACE,
                        request
                    )
                    status.text = "Sync queued. The report updates when background sync completes."
                }
            }
        }
        pauseButton = Button(this).apply {
            setOnClickListener {
                val paused = !isPaused()
                prefs.edit().putBoolean("tracking_paused", paused).apply()
                if (paused) {
                    WorkManager.getInstance(this@MainActivity)
                        .cancelUniqueWork("educonnect_usage_sync")
                    WorkManager.getInstance(this@MainActivity)
                        .cancelUniqueWork("educonnect_usage_sync_now")
                } else if (hasUsagePermission() && isConfigured()) {
                    scheduleSync()
                }
                refreshTracking()
            }
        }
        layout.addView(explanation)
        layout.addView(status)
        layout.addView(openSettings)
        layout.addView(baseUrl)
        layout.addView(apiToken)
        layout.addView(save)
        layout.addView(syncNow)
        layout.addView(pauseButton)
        setContentView(layout)
        refreshTracking()
    }

    override fun onResume() {
        super.onResume()
        refreshTracking()
    }

    private fun refreshTracking() {
        val prefs = CompanionPreferences.get(this)
        val paused = prefs.getBoolean("tracking_paused", false)
        when {
            !hasUsagePermission() -> status.text = "Usage Access permission not granted. Tracking is unavailable."
            paused -> status.text = "Tracking is paused."
            !isConfigured() -> status.text = "Usage Access granted. Configure the HTTPS server and API token to sync."
            else -> {
                val lastSync = prefs.getLong("last_sync_at", 0L)
                val lastStatus = prefs.getString("last_sync_status", "Waiting for first sync")
                status.text = if (lastSync > 0) {
                    "Usage Access granted · Last sync ${DateFormat.getDateTimeInstance().format(Date(lastSync))} · $lastStatus"
                } else {
                    "Usage Access granted · $lastStatus"
                }
                scheduleSync()
            }
        }
        pauseButton.text = if (paused) "Resume tracking" else "Pause tracking"
    }

    private fun isConfigured(): Boolean {
        val prefs = CompanionPreferences.get(this)
        return (prefs.getString("base_url", "") ?: "").startsWith("https://") &&
            !(prefs.getString("api_token", "") ?: "").isBlank()
    }

    private fun isPaused(): Boolean =
        CompanionPreferences.get(this).getBoolean("tracking_paused", false)

    private fun hasUsagePermission(): Boolean {
        val appOps = getSystemService(Context.APP_OPS_SERVICE) as AppOpsManager
        val mode = appOps.checkOpNoThrow(
            AppOpsManager.OPSTR_GET_USAGE_STATS,
            Process.myUid(),
            packageName
        )
        return mode == AppOpsManager.MODE_ALLOWED
    }

    private fun scheduleSync() {
        val request = PeriodicWorkRequestBuilder<SyncWorker>(6, TimeUnit.HOURS)
            .setConstraints(networkConstraints())
            .build()
        WorkManager.getInstance(this).enqueueUniquePeriodicWork(
            "educonnect_usage_sync",
            ExistingPeriodicWorkPolicy.KEEP,
            request
        )
    }

    private fun networkConstraints(): Constraints = Constraints.Builder()
        .setRequiredNetworkType(NetworkType.CONNECTED)
        .setRequiresBatteryNotLow(true)
        .build()
}
