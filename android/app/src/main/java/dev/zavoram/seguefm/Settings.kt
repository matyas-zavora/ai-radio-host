package dev.zavoram.seguefm

import android.content.Context

/** Settings and keys, in the app's private storage (no other app can read it). */
class Settings(ctx: Context) {
    private val p = ctx.getSharedPreferences("segue", Context.MODE_PRIVATE)

    private fun str(k: String, d: String) = p.getString(k, d) ?: d
    private fun put(k: String, v: Any) = p.edit().apply {
        when (v) { is Int -> putInt(k, v); is Boolean -> putBoolean(k, v); else -> putString(k, v.toString()) }
    }.apply()

    var claudeKey get() = str("claude_key", ""); set(v) = put("claude_key", v)
    var workspaceId get() = str("workspace_id", ""); set(v) = put("workspace_id", v)
    var googleKey get() = str("google_key", ""); set(v) = put("google_key", v)   // service account JSON
    var model get() = str("model", "claude-sonnet-5"); set(v) = put("model", v)
    var effort get() = str("effort", "medium"); set(v) = put("effort", v)
    var language get() = str("language", "en"); set(v) = put("language", v)
    var hostName get() = str("host_name", ""); set(v) = put("host_name", v)
    var personality get() = str("personality", DEFAULT_PERSONALITY); set(v) = put("personality", v)
    var stationName get() = str("station", "Segue FM"); set(v) = put("station", v)
    var stationEvery get() = p.getInt("station_every", 4); set(v) = put("station_every", v)
    var everyN get() = p.getInt("every_n", 3); set(v) = put("every_n", v)
    var transition get() = str("transition", "pause"); set(v) = put("transition", v)   // pause | duck
    val minPlayedSeconds get() = p.getInt("min_played", 30)
    val leadMs get() = p.getInt("lead_ms", 800).toLong()
    val minSeconds get() = p.getInt("min_seconds", 15)
    val maxSeconds get() = p.getInt("max_seconds", 25)

    companion object {
        const val DEFAULT_PERSONALITY = "a warm late-night radio DJ: relaxed and smooth, a little witty, " +
            "talks like a friend keeping the listener company"
    }
}
