package dev.zavoram.seguefm

import android.content.Context
import androidx.compose.runtime.mutableIntStateOf
import org.json.JSONArray
import org.json.JSONObject

/** A saved host: name, personality and a voice per language ("" = the phone's own voice). */
data class Host(val name: String, val personality: String, val voices: Map<String, String> = emptyMap())

/** Settings and keys, in the app's private storage (no other app can read it). */
class Settings(ctx: Context) {
    private val p = ctx.getSharedPreferences("segue", Context.MODE_PRIVATE)

    private fun str(k: String, d: String) = p.getString(k, d) ?: d
    private fun put(k: String, v: Any) {
        p.edit().apply {
            when (v) { is Int -> putInt(k, v); is Boolean -> putBoolean(k, v); else -> putString(k, v.toString()) }
        }.apply()
        rev.intValue++
    }

    var claudeKey get() = str("claude_key", ""); set(v) = put("claude_key", v)
    var workspaceId get() = str("workspace_id", ""); set(v) = put("workspace_id", v)
    var model get() = str("model", "claude-sonnet-5"); set(v) = put("model", v)
    var effort get() = str("effort", "medium"); set(v) = put("effort", v)
    var language get() = str("language", "en"); set(v) = put("language", v)
    var stationName get() = str("station", "Segue FM"); set(v) = put("station", v)
    var stationEvery get() = p.getInt("station_every", 4); set(v) = put("station_every", v)
    var everyN get() = p.getInt("every_n", 3); set(v) = put("every_n", v)
    var transition get() = str("transition", "pause"); set(v) = put("transition", v)   // pause | duck | jingle
    var jingleFade get() = p.getBoolean("jingle_fade", true); set(v) = put("jingle_fade", v)
    var jingleStart get() = str("jingle_start", ""); set(v) = put("jingle_start", v)   // "" built-in | station-id | none
    var jingleEnd get() = str("jingle_end", ""); set(v) = put("jingle_end", v)
    var bed get() = str("bed", ""); set(v) = put("bed", v)                             // "" built-in | none
    var bedLevel get() = p.getInt("bed_level", 14); set(v) = put("bed_level", v)
    var voiceVolume get() = p.getInt("voice_volume", 100); set(v) = put("voice_volume", v)
    var rotation get() = p.getBoolean("rotation", false); set(v) = put("rotation", v)
    var rotationMinutes get() = p.getInt("rotation_minutes", 60); set(v) = put("rotation_minutes", v)
    var googleEmail get() = str("google_email", ""); set(v) = put("google_email", v)
    var googleKey get() = str("google_key", ""); set(v) = put("google_key", v)         // PKCS#8 DER, base64
    /** The first-start tutorial was finished or skipped; existing setups (a key already there) skip it. */
    var tutorialDone get() = p.getBoolean("tutorial_done", claudeKey.isNotBlank()); set(v) = put("tutorial_done", v)
    /** The tour was offered after the setup (taken or not); Settings → Help has it anyway. */
    var tourOffered get() = p.getBoolean("tour_offered", false); set(v) = put("tour_offered", v)
    var checkUpdates get() = p.getBoolean("check_updates", true); set(v) = put("check_updates", v)
    var googleFallback get() = p.getBoolean("google_fallback", true); set(v) = put("google_fallback", v)
    // shortcut: the free tier is shared with the PC app, which counts its own use; a third each
    // keeps both under it, raise it if only one of them uses Google
    val googleMonthlyChars get() = p.getInt("google_chars_limit", 300_000)
    val minPlayedSeconds get() = p.getInt("min_played", 30)
    val leadMs get() = p.getInt("lead_ms", 800).toLong()
    val minSeconds get() = p.getInt("min_seconds", 15)
    val maxSeconds get() = p.getInt("max_seconds", 25)
    val hasGoogle get() = googleEmail.isNotBlank() && googleKey.isNotBlank()

    /** The saved hosts, in rotation order; the first run's single host comes from the old keys. */
    var hosts: List<Host>
        get() {
            val raw = p.getString("hosts", null)
                ?: return listOf(Host(str("host_name", ""), str("personality", DEFAULT_PERSONALITY)))
            val a = JSONArray(raw)
            return (0 until a.length()).map { i ->
                val o = a.getJSONObject(i)
                val v = o.optJSONObject("voices") ?: JSONObject()
                Host(o.getString("name"), o.getString("personality"), v.keys().asSequence().associateWith { v.getString(it) })
            }
        }
        set(list) = put("hosts", JSONArray(list.map {
            JSONObject().put("name", it.name).put("personality", it.personality).put("voices", JSONObject(it.voices))
        }).toString())

    var hostName get() = str("host_name", ""); set(v) = put("host_name", v)
    val host: Host get() = hosts.let { h -> h.find { it.name == hostName } ?: h.first() }
    val personality get() = host.personality
    /** The active host's voice for the language: a Google voice name, or "" for the phone's own. */
    val voice get() = host.voices[language].orEmpty().takeIf { hasGoogle }.orEmpty()

    /** Replace one host (by its old name) and keep its place in the list. */
    fun saveHost(old: String, h: Host) {
        require(h.name == old || hosts.none { it.name == h.name }) { "A host named \"${h.name}\" already exists." }
        hosts = hosts.map { if (it.name == old) h else it }
        if (hostName == old) hostName = h.name
    }

    /** select: make them the host on the mic (not while on air: that's a handover). */
    fun addHost(h: Host, select: Boolean) {
        require(hosts.none { it.name == h.name }) { "A host named \"${h.name}\" already exists." }
        hosts = hosts + h
        if (select) hostName = h.name
    }

    fun deleteHost(name: String) {
        require(hosts.size > 1) { "Can't delete the only host." }
        hosts = hosts.filter { it.name != name }
        if (hostName == name) hostName = hosts.first().name
    }

    companion object {
        const val DEFAULT_PERSONALITY = "a warm late-night radio DJ: relaxed and smooth, a little witty, " +
            "talks like a friend keeping the listener company"
        /** Bumped on every change, so the screens redraw (Compose reads it). */
        val rev = mutableIntStateOf(0)
    }
}
