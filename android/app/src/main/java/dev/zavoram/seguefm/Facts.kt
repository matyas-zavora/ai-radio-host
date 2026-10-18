package dev.zavoram.seguefm

import android.util.Log
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

/** Real facts about a track from MusicBrainz and Wikipedia (port of facts.py). Never throws. */
class Facts(languages: List<String>) {
    private val langs = (languages + "en").distinct()
    private var mbLast = 0L

    fun find(t: Track): List<String> {
        val title = baseTitle(t.title)
        val artist = t.artists.firstOrNull() ?: ""
        val out = mutableListOf<String>()
        for (step in listOf(::mbArtist, ::wikiSong, ::wikiArtist, ::wikiAlbum)) {
            try {
                out += step(t, title, artist)
            } catch (e: Exception) {
                Log.d(TAG, "fact lookup failed: $e")
            }
        }
        return out
    }

    // ---------- MusicBrainz (1 request/second) ----------

    private fun mb(entity: String, query: String): JSONObject {
        synchronized(this) {
            val wait = mbLast + 1100 - System.currentTimeMillis()
            if (wait > 0) Thread.sleep(wait)
            mbLast = System.currentTimeMillis()
        }
        return get("https://musicbrainz.org/ws/2/$entity", "query" to query, "fmt" to "json", "limit" to "5")
    }

    private fun q(s: String) = "\"" + s.replace("\\", "").replace("\"", "") + "\""

    private fun mbArtist(t: Track, title: String, artist: String): List<String> {
        val arr = mb("artist", "artist:${q(artist)}").optJSONArray("artists") ?: return emptyList()
        for (i in 0 until arr.length()) {
            val a = arr.getJSONObject(i)
            if (a.optInt("score") < 95 || norm(a.optString("name")) != norm(artist)) continue
            val bits = mutableListOf<String>()
            val kind = a.optString("type").lowercase()
            if (kind.isNotEmpty() && kind != "other") bits += "is a $kind"
            val area = (a.optJSONObject("begin-area") ?: a.optJSONObject("area"))?.optString("name").orEmpty()
            if (area.isNotEmpty()) bits += "from $area"
            val begin = a.optJSONObject("life-span")?.optString("begin").orEmpty()
            if (begin.isNotEmpty()) bits += "${if (kind == "group") "formed" else "born/started"} $begin"
            a.optString("disambiguation").takeIf { it.isNotEmpty() }?.let { bits += "($it)" }
            val tagArr = a.optJSONArray("tags")
            val tags = (0 until (tagArr?.length() ?: 0)).map { tagArr!!.getJSONObject(it) }
                .sortedByDescending { it.optInt("count") }
                .filter { it.optInt("count") > 0 && CLEAN_TAG.matches(it.optString("name")) }
                .take(4).map { it.optString("name") }
            val name = a.optString("name", artist)   // MusicBrainz's own spelling, not Spotify's
            val out = mutableListOf<String>()
            if (bits.isNotEmpty()) out += "MusicBrainz: $name ${bits.joinToString(", ")}."
            if (tags.isNotEmpty()) out += "MusicBrainz: genre tags for $name: ${tags.joinToString(", ")}."
            return out
        }
        return emptyList()
    }

    // ---------- Wikipedia ----------

    private fun get(url: String, vararg params: Pair<String, String>): JSONObject {
        val full = if (params.isEmpty()) url else url + "?" +
            params.joinToString("&") { (k, v) -> "$k=" + URLEncoder.encode(v, "UTF-8") }
        repeat(2) { attempt ->
            val c = URL(full).openConnection() as HttpURLConnection
            c.connectTimeout = 3000; c.readTimeout = 6000
            c.setRequestProperty("User-Agent", USER_AGENT)
            try {
                val code = c.responseCode
                if ((code == 429 || code == 503) && attempt == 0) {   // MusicBrainz rate-limits with 503
                    Thread.sleep((c.getHeaderField("Retry-After")?.toLongOrNull() ?: 1) * 1000)
                    return@repeat
                }
                if (code !in 200..299) throw java.io.IOException("HTTP $code")
                return JSONObject(c.inputStream.bufferedReader().readText())
            } finally {
                c.disconnect()
            }
        }
        return JSONObject()
    }

    private fun wikiFind(query: String, accept: (String, String) -> Boolean, label: String): List<String> {
        for (lang in langs) {
            val pages = get("https://$lang.wikipedia.org/w/rest.php/v1/search/page", "q" to query, "limit" to "5")
                .optJSONArray("pages") ?: continue
            for (i in 0 until pages.length()) {
                val page = pages.getJSONObject(i)
                val desc = page.optString("description")
                if (!accept(page.optString("title"), desc)) continue
                val s = get("https://$lang.wikipedia.org/api/rest_v1/page/summary/" +
                            URLEncoder.encode(page.getString("key"), "UTF-8").replace("+", "%20"))
                val extract = s.optString("extract")
                if (s.optString("type") == "disambiguation" || extract.isEmpty()) continue
                if (!accept(s.optString("title"), desc + " " + extract.take(300))) continue
                return listOf("Wikipedia ($lang, $label '${s.optString("title")}'): ${sentences(extract)}")
            }
        }
        return emptyList()
    }

    private fun wikiSong(t: Track, title: String, artist: String): List<String> {
        val a = norm(artist)
        return wikiFind("$title $artist song",
            { tt, d -> norm(title) in norm(tt) && SONG_WORDS.containsMatchIn(d) && a in norm(d) }, "song")
    }

    private fun wikiArtist(t: Track, title: String, artist: String): List<String> {
        val a = norm(artist)
        return wikiFind(artist, { tt, d -> norm(tt).startsWith(a) && MUSIC_WORDS.containsMatchIn(d) }, "artist")
    }

    private fun wikiAlbum(t: Track, title: String, artist: String): List<String> {
        val album = baseTitle(t.album)
        if (album.isEmpty() || norm(album) == norm(title)) return emptyList()   // singles: album page == song page
        val a = norm(artist)
        return wikiFind("$album $artist album",
            { tt, d -> norm(album) in norm(tt) && ALBUM_WORDS.containsMatchIn(d) && a in norm(d) }, "album")
    }

    companion object {
        private const val TAG = "SegueFacts"
        // Wikimedia and MusicBrainz ask for a contact in the User-Agent.
        const val USER_AGENT = "segue-fm-android/0.1 (+https://github.com/matyas-zavora/ai-radio-host)"
        private val MUSIC_WORDS = Regex(
            "singer|band|rapper|musician|\\bdj\\b|producer|group|duo|trio|composer|songwriter|" +
            "vocalist|orchestra|zpěv|skupin|kapel|hudebn|raper|producent|skladatel|písničkář",
            RegexOption.IGNORE_CASE)
        private val SONG_WORDS = Regex("\\bsong\\b|\\bsingle\\b|píseň|písn|singl", RegexOption.IGNORE_CASE)
        private val ALBUM_WORDS = Regex("\\balbum\\b|\\bep\\b|mixtape|soundtrack", RegexOption.IGNORE_CASE)
        private val CLEAN_TAG = Regex("[a-z][a-z &'-]{1,24}")
        private val SUFFIX = Regex("\\s+-\\s+.*$")
        private val BRACKETS = Regex(
            "\\s*[(\\[][^)\\]]*(feat\\.|ft\\.|with |remaster|version|edit|mix|live|mono|stereo|demo)[^)\\]]*[)\\]]",
            RegexOption.IGNORE_CASE)

        /** " - Remastered 2011", " (feat. X)", "[Live]" ... off. */
        fun baseTitle(title: String): String =
            BRACKETS.replace(title, "").replace(SUFFIX, "").trim().ifEmpty { title }

        private fun sentences(text: String, max: Int = 700): String {
            val t = Regex("\\[[^\\]]{1,30}]").replace(text, "").split(Regex("\\s+")).joinToString(" ")
            if (t.length <= max) return t
            val cut = t.take(max)
            return cut.take(cut.lastIndexOf(". ") + 1).ifEmpty { cut }
        }
    }
}
