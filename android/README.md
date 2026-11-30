# EduConnect Android Companion

This companion app reads only aggregate daily application foreground durations through Android `UsageStatsManager`.

It does **not** collect messages, passwords, browsing content, accessibility events or notification content.

## Setup

1. Build and install the app on an Android device (Android 8.0 or later).
2. In EduConnect, sign in as the student, open the usage settings, and explicitly enable Android usage tracking. The student can revoke this consent at any time.
3. Open the companion, enter the EduConnect HTTPS server URL and the student's API token, then save. The server URL must use HTTPS outside local development.
4. Tap **Grant Usage Access** and enable EduConnect in Android's Usage Access settings.
5. Tap **Sync now** to verify setup. The companion shows permission, network and last-sync status; the website's device status is also available on the student's usage page.

The app stores its server URL and token in Android encrypted preferences. It queries aggregate daily foreground duration from `UsageStatsManager` for the rolling last 30 days, then syncs in batches. It does not collect messages, passwords, browsing contents, accessibility events or notification contents. App categories are best-effort heuristics and may be inaccurate.

WorkManager schedules a periodic sync approximately every six hours, requiring network connectivity and excluding low-battery periods. This is not real-time monitoring. WorkManager persists across device restarts; re-querying the rolling window allows later syncs to fill gaps after offline periods. Pausing in the companion cancels scheduled work. Revoking website consent invalidates the device credential so subsequent syncs are rejected.

The manifest uses `QUERY_ALL_PACKAGES` to look up human-readable names for apps returned by UsageStats. Distributing through Google Play may require a package-visibility declaration/review and an appropriate privacy policy.

## Build

Open `android/` in Android Studio and build the `app` debug variant. This checkout does not contain `gradlew`; install/configure Gradle through Android Studio before using a command-line build.

The APK is produced at `app/build/outputs/apk/debug/app-debug.apk`.

## Validation

Automatic tracking has not yet been validated on a physical Android device. Before production use, test Usage Access, initial consent, successful sync, airplane-mode recovery, pause/resume, server-side consent revocation and token removal. Do not claim production tracking is verified until those checks pass over HTTPS.
