package org.educonnect.companion

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey

object CompanionPreferences {
    private const val SECURE_NAME = "educonnect_secure"
    private const val LEGACY_NAME = "educonnect"
    private val preferenceKeys = listOf(
        "base_url",
        "api_token",
        "device_id",
        "tracking_paused",
        "last_sync_at",
        "last_sync_count",
        "last_sync_status"
    )

    fun get(context: Context): SharedPreferences {
        val appContext = context.applicationContext
        val masterKey = MasterKey.Builder(appContext)
            .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
            .build()
        val secure = EncryptedSharedPreferences.create(
            appContext,
            SECURE_NAME,
            masterKey,
            EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
            EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
        )
        migrateLegacyPreferences(appContext, secure)
        return secure
    }

    private fun migrateLegacyPreferences(
        context: Context,
        secure: SharedPreferences
    ) {
        val legacy = context.getSharedPreferences(LEGACY_NAME, Context.MODE_PRIVATE)
        val existing = legacy.all
        if (existing.isEmpty()) return

        val editor = secure.edit()
        for (key in preferenceKeys) {
            if (secure.contains(key)) continue
            when (val value = existing[key]) {
                is String -> editor.putString(key, value)
                is Boolean -> editor.putBoolean(key, value)
                is Int -> editor.putInt(key, value)
                is Long -> editor.putLong(key, value)
            }
        }
        check(editor.commit()) { "Could not migrate encrypted companion settings." }
        check(legacy.edit().clear().commit()) { "Could not remove unencrypted companion settings." }
    }
}
