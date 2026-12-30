package run.freefall.android

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager

object AppLauncherHelper {
    private val knownAliases = mapOf(
        "chrome" to listOf("com.android.chrome", "com.chrome.beta"),
        "browser" to listOf("com.android.chrome", "com.sec.android.app.sbrowser"),
        "settings" to listOf("com.android.settings"),
        "youtube" to listOf("com.google.android.youtube"),
        "whatsapp" to listOf("com.whatsapp"),
        "gmail" to listOf("com.google.android.gm"),
        "maps" to listOf("com.google.android.apps.maps"),
        "camera" to listOf("com.sec.android.app.camera", "com.android.camera2"),
        "play store" to listOf("com.android.vending"),
        "pocketpal" to listOf("com.pocketpalai", "ai.pocketpal")
    )

    fun resolvePackage(context: Context, query: String): String? {
        val clean = query.trim().lowercase()
        if (clean.isEmpty()) return null
        val pm = context.packageManager

        // Direct package name check
        if (clean.contains('.') && pm.getLaunchIntentForPackage(query.trim()) != null) {
            return query.trim()
        }

        // Known alias lookup
        for ((alias, pkgs) in knownAliases) {
            if (clean == alias || clean.contains(alias)) {
                for (pkg in pkgs) {
                    if (pm.getLaunchIntentForPackage(pkg) != null) return pkg
                }
            }
        }

        // Fuzzy match against installed launchable apps
        val mainIntent = Intent(Intent.ACTION_MAIN, null).addCategory(Intent.CATEGORY_LAUNCHER)
        val apps = pm.queryIntentActivities(mainIntent, PackageManager.MATCH_ALL)
        var containsMatch: String? = null
        for (ri in apps) {
            val label = ri.loadLabel(pm)?.toString()?.trim()?.lowercase().orEmpty()
            val pkg = ri.activityInfo?.packageName.orEmpty()
            if (label == clean) return pkg
            if (containsMatch == null && (label.contains(clean) || clean.contains(label) || pkg.lowercase().contains(clean))) {
                containsMatch = pkg
            }
        }
        return containsMatch
    }
}
