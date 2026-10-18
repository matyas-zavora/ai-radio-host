package dev.zavoram.seguefm

import android.content.Context
import org.json.JSONObject
import java.io.File
import java.time.DayOfWeek
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.temporal.TemporalAdjusters

/**
 * Usage statistics (port of stats.py): one JSON line per event in the app's own storage, never
 * sent anywhere. Counts and costs only, no song names (Spotify's terms restrict storing their data).
 */
object Stats {
    val SKIPS = mapOf("late" to "Not ready in time", "music" to "The music changed",
                      "error" to "Something failed", "handover" to "Handover came too late")
    const val DAYS = 30   // the chart
    private lateinit var file: File

    fun init(ctx: Context) { file = File(ctx.filesDir, "stats.jsonl") }

    /** kind: "made" (AI + voice spent), "played", "skipped" (why = a SKIPS key), "air" (s). */
    @Synchronized
    fun record(kind: String, vararg fields: Pair<String, Any>) {
        val o = JSONObject().put("k", kind).put("t", System.currentTimeMillis() / 1000)
        fields.forEach { (k, v) -> o.put(k, v) }
        runCatching { file.appendText(o.toString() + "\n") }
    }

    fun load(): List<JSONObject> = runCatching { file.readLines() }.getOrDefault(emptyList())
        .mapNotNull { runCatching { JSONObject(it) }.getOrNull() }   // a line cut off by a crash
        .filter { it.has("k") && it.has("t") }

    @Synchronized fun reset() { file.delete() }

    class HostStats(var breaks: Int = 0, var air: Double = 0.0, var farewell: Int = 0, var arrival: Int = 0)

    class Summary {
        var today = 0; var week = 0; var all = 0; var skipped = 0; var made = 0
        var air = 0.0; var cost = 0.0; var costMonth = 0.0; var tokensIn = 0L; var tokensOut = 0L
        val reasons = mutableMapOf<String, Int>()
        val models = mutableMapOf<String, Double>()
        val hosts = linkedMapOf<String, HostStats>()
        val days = linkedMapOf<LocalDate, IntArray>()   // [played, skipped]
        var playedShare: Double? = null
        var costPerBreak = 0.0
        var monthEstimate = 0.0
    }

    fun summary(events: List<JSONObject> = load(), today: LocalDate = LocalDate.now()): Summary {
        val s = Summary()
        val week = today.with(TemporalAdjusters.previousOrSame(DayOfWeek.MONDAY))
        val month = today.withDayOfMonth(1)
        for (i in DAYS - 1 downTo 0) s.days[today.minusDays(i.toLong())] = IntArray(2)
        for (e in events) {
            val day = Instant.ofEpochSecond(e.getLong("t")).atZone(ZoneId.systemDefault()).toLocalDate()
            when (e.getString("k")) {
                "played" -> {
                    s.all++
                    if (day == today) s.today++
                    if (!day.isBefore(week)) s.week++
                    val h = s.hosts.getOrPut(e.optString("host")) { HostStats() }
                    h.breaks++
                    when (e.optString("type")) { "farewell" -> h.farewell++; "arrival" -> h.arrival++ }
                    s.days[day]?.let { it[0]++ }
                }
                "skipped" -> {
                    s.skipped++
                    val why = SKIPS[e.optString("why")] ?: SKIPS.getValue("error")
                    s.reasons[why] = (s.reasons[why] ?: 0) + 1
                    s.days[day]?.let { it[1]++ }
                }
                "made" -> {
                    val cost = e.optDouble("cost", 0.0)
                    s.made++
                    s.cost += cost
                    if (!day.isBefore(month)) s.costMonth += cost
                    val m = e.optString("model", "?")
                    s.models[m] = (s.models[m] ?: 0.0) + cost
                    s.tokensIn += e.optLong("in")
                    s.tokensOut += e.optLong("out")
                }
                "air" -> {
                    val sec = e.optDouble("s", 0.0)
                    s.air += sec
                    s.hosts.getOrPut(e.optString("host")) { HostStats() }.air += sec
                }
            }
        }
        val tried = s.all + s.skipped
        s.playedShare = if (tried > 0) s.all.toDouble() / tried else null
        s.costPerBreak = if (s.made > 0) s.cost / s.made else 0.0
        s.monthEstimate = s.costMonth / today.dayOfMonth * today.lengthOfMonth()
        return s
    }
}
