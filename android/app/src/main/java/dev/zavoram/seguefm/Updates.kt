package dev.zavoram.seguefm

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings as AndroidSettings
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

/** A newer release on GitHub that has a phone app in it. */
class Release(val version: String, val apk: String, val page: String)

/**
 * Updates from GitHub releases (like updates.py on the PC): the app downloads the new APK and
 * Android asks you to install it. Android only installs it over this app if it's signed with the
 * same key, so a download that isn't ours can't replace the app.
 */
object Updates {
    private const val LATEST = "https://api.github.com/repos/matyas-zavora/ai-radio-host/releases/latest"

    fun parse(v: String) = Regex("""v?(\d+(?:\.\d+)*)""").matchEntire(v.trim())?.groupValues?.get(1)
        ?.split('.')?.map { it.toInt() }

    fun isNewer(tag: String, current: String): Boolean {
        val a = parse(tag) ?: return false
        val b = parse(current) ?: return false
        for (i in 0 until maxOf(a.size, b.size)) {
            val x = a.getOrElse(i) { 0 }; val y = b.getOrElse(i) { 0 }
            if (x != y) return x > y
        }
        return false
    }

    /** The latest release if it's newer than this app and has an APK; null otherwise. Network: call off the UI thread. */
    fun check(current: String): Release? {
        val c = URL(LATEST).openConnection() as HttpURLConnection
        val data = try {
            c.connectTimeout = 5000
            c.readTimeout = 5000
            c.setRequestProperty("Accept", "application/vnd.github+json")
            if (c.responseCode != 200) return null
            JSONObject(c.inputStream.bufferedReader().readText())
        } finally {
            c.disconnect()
        }
        val tag = data.getString("tag_name")
        if (!isNewer(tag, current)) return null
        val assets = data.optJSONArray("assets") ?: return null
        val apk = (0 until assets.length()).map { assets.getJSONObject(it) }
            .firstOrNull { it.optString("name").endsWith(".apk") }?.getString("browser_download_url") ?: return null
        return Release(tag.removePrefix("v"), apk, data.optString("html_url"))
    }

    /** Download the APK (off the UI thread). */
    fun download(ctx: Context, r: Release): File {
        val f = File(ctx.cacheDir, "update/segue-fm.apk").apply { parentFile!!.mkdirs(); delete() }
        val c = URL(r.apk).openConnection() as HttpURLConnection   // follows GitHub's redirect to its file host
        try {
            c.connectTimeout = 10_000
            c.readTimeout = 30_000
            if (c.responseCode != 200) throw IllegalStateException("download failed: HTTP ${c.responseCode}")
            c.inputStream.use { i -> f.outputStream().use { i.copyTo(it) } }
        } finally {
            c.disconnect()
        }
        return f
    }

    /** Hand the APK to Android's installer; the first time, Android asks to allow installs from Segue FM. */
    fun install(ctx: Context, apk: File): Boolean {
        if (!ctx.packageManager.canRequestPackageInstalls()) {
            ctx.startActivity(Intent(AndroidSettings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${ctx.packageName}")))
            return false
        }
        val uri = FileProvider.getUriForFile(ctx, "${ctx.packageName}.files", apk)
        ctx.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
        return true
    }
}
