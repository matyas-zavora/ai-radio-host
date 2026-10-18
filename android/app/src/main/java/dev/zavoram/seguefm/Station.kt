package dev.zavoram.seguefm

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaPlayer
import android.util.Log
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.Future

/** A break, ready to play. */
class Break(val next: Track, val script: String, val audio: File, val seconds: Double)

/** Everything about the break that follows the current song. */
class Plan(val forTrack: Track) {
    var next: Track? = null
    var gen: Future<Break>? = null
    var cancelled: String? = null
    var done = false
    val ready: Break?
        get() = gen?.takeIf { it.isDone && !it.isCancelled }?.let { runCatching { it.get() }.getOrNull() }
}

/**
 * The radio loop (port of loop.py, Android edition): counts songs, prepares a break while the
 * last song before it plays, and plays it when that song ends. Spotify's own play queue says
 * what comes next, so no Spotify login is needed on the phone.
 */
class Station(private val ctx: Context, private val s: Settings, private val log: (String) -> Unit) {
    private val spotify = Spotify(ctx)
    private val facts = Facts(listOf(s.language))
    private val writer = ScriptWriter(s)
    private val voice = Voice(ctx, s.language)
    private val pool = Executors.newFixedThreadPool(2)
    private val audio = ctx.getSystemService(AudioManager::class.java)

    @Volatile var stopped = false
    @Volatile var lastState: PlayerState? = null
    @Volatile var talking: Track? = null
    @Volatile var forceBreak = false
    var counter = 0
        private set
    var plan: Plan? = null
        private set
    val history = ArrayDeque<Break>()

    private var cur: Track? = null
    private var curMaxPos = 0L
    private var curCounted = false
    private var breaksWritten = 0
    private var clockHour = ""

    fun run() {
        log("On air: a break every ${s.everyN} song${if (s.everyN != 1) "s" else ""}, ${s.transition}, ${s.model}")
        var lastError: String? = null
        while (!stopped) {
            try {
                tick()
                lastError = null
            } catch (e: Exception) {   // keep the loop going; log each new error once
                lastState = null
                val where = "${e.javaClass.name}@${e.stackTrace.firstOrNull()}"
                if (where != lastError) {
                    lastError = where
                    Log.e(TAG, "loop error", e)
                    log("Error, carrying on: $e")
                }
            }
            Thread.sleep(TICK)
        }
        pool.shutdownNow()
        voice.shutdown()
        log("Off air.")
    }

    private fun tick() {
        val st = spotify.state()
        lastState = st
        if (st == null) return
        if (!st.track.sameAs(cur)) onTrackChange(st) else curMaxPos = maxOf(curMaxPos, st.positionMs)

        if (counter + 1 < s.everyN && !forceBreak) return   // no break after this song
        val p = plan ?: Plan(st.track).also { plan = it; log("Break due after this song (${st.track})") }
        if (p.done || p.cancelled != null) return

        p.gen?.let { g ->
            if (g.isDone && runCatching { g.get() }.isFailure) {
                val e = runCatching { g.get() }.exceptionOrNull()?.cause
                return cancel(p, "making the break failed: $e", "error")
            }
        }
        val rem = st.remainingMs
        val nxt = st.next
        when {
            nxt == null -> if (rem < MIN_REGEN_MS) return cancel(p, "Spotify's queue is empty", "music")
            p.next == null -> {
                if (rem < MIN_REGEN_MS) return cancel(p, "too little time left to prepare a break", "late")
                prepare(p, nxt, st.track)
            }
            !nxt.sameAs(p.next) -> {
                if (rem < MIN_REGEN_MS) return cancel(p, "the queue changed too late to rewrite the break", "music")
                log("Queue changed: next is now $nxt")
                p.gen?.cancel(true)
                prepare(p, nxt, st.track)
            }
        }
        if (!st.playing) return
        val brk = p.ready ?: run {
            if (rem <= s.leadMs) cancel(p, "the break wasn't ready when the song ended", "late")
            return
        }
        if (s.transition == "duck") {
            val startAt = (brk.seconds * 500).toLong() + FADE_MS   // the next song starts mid-clip
            if (rem <= startAt && st.durationMs >= startAt + 5000) return breakNow(p, brk, duck = true)
        }
        if (rem <= s.leadMs) breakNow(p, brk, duck = false)
    }

    private fun onTrackChange(st: PlayerState) {
        val prev = cur
        if (prev != null && !curCounted) {
            if (curMaxPos >= s.minPlayedSeconds * 1000L) counter++
            else log("Not counted: $prev (played only ${curMaxPos / 1000}s)")
        }
        plan?.let { if (!it.done && it.cancelled == null) cancel(it, "the song changed before the break", "music") }
        plan = null
        cur = st.track
        curMaxPos = st.positionMs
        curCounted = false
        log("Now playing: ${st.track} (${counter}/${s.everyN} toward the next break)")
    }

    private fun prepare(p: Plan, next: Track, previous: Track) {
        p.next = next
        log("Up next: $next, preparing the break")
        p.gen = pool.submit<Break> { generate(next, previous) }
    }

    fun cancel(p: Plan, reason: String, why: String) {
        if (p.cancelled == null) {
            p.cancelled = reason
            log("Skipping the break: $reason")
            // stats.record("skipped", why) comes with the Stats screen
        }
    }

    private fun generate(next: Track, previous: Track): Break {
        val t0 = System.currentTimeMillis()
        val found = facts.find(next)
        val script = writer.write(next, found, previous, mentionStation(), mentionTime())
        log("Script (${found.size} facts, ${script.split(' ').size} words): $script")
        writer.usage?.let { log("Claude: ${it.input} in / ${it.output} out tokens, ~$%.4f".format(it.cost)) }
        val dir = File(ctx.cacheDir, "breaks").apply { mkdirs() }
        dir.listFiles()?.sortedBy { it.lastModified() }?.dropLast(10)?.forEach { it.delete() }   // keep the last 10
        val file = voice.synthesize(script, File(dir, "break-${System.currentTimeMillis()}.wav"))
        val seconds = Voice.seconds(file)
        log("Voice ready: %.1fs (%.1fs to prepare)".format(seconds, (System.currentTimeMillis() - t0) / 1000.0))
        return Break(next, script, file, seconds)
    }

    /** The first break, then every Nth: counted here, the AI writes each break without seeing the others. */
    private fun mentionStation(): Boolean {
        if (s.stationName.isBlank()) return false
        return breaksWritten++ % maxOf(1, s.stationEvery) == 0
    }

    /** At most once an hour, like a real time check. */
    private fun mentionTime(): Boolean {
        val hour = SimpleDateFormat("yyyy-MM-dd HH", Locale.ROOT).format(Date())
        if (hour == clockHour) return false
        clockHour = hour
        return true
    }

    /**
     * Audio focus does the work: Spotify pauses (pause mode) or gets quieter (duck mode) while the
     * host talks, and comes back by itself when the focus is given back.
     */
    private fun breakNow(p: Plan, brk: Break, duck: Boolean) {
        p.done = true
        forceBreak = false
        counter = 0
        curCounted = true   // the ending song belongs to the cycle we just closed
        history.addFirst(brk)
        while (history.size > 50) history.removeLast()
        log("ON AIR${if (duck) " over the music" else ""}: introducing ${brk.next}")
        val attrs = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()
        val focus = AudioFocusRequest.Builder(
            if (duck) AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK else AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
            .setAudioAttributes(attrs).setWillPauseWhenDucked(false).build()
        audio.requestAudioFocus(focus)
        var pausedByUs = false
        val player = MediaPlayer()
        talking = brk.next
        try {
            if (!duck) {
                Thread.sleep(300)
                if (spotify.state()?.playing == true) { spotify.pause(); pausedByUs = true }   // didn't pause for focus
            }
            player.setAudioAttributes(attrs)
            player.setDataSource(brk.audio.path)
            player.prepare()
            player.start()
            while (player.isPlaying && !stopped) Thread.sleep(100)
        } finally {
            talking = null
            player.release()
            audio.abandonAudioFocusRequest(focus)
            if (!duck) {
                Thread.sleep(1500)
                if (pausedByUs || spotify.state()?.playing == false) spotify.play()
            }
        }
    }

    companion object {
        private const val TAG = "SegueStation"
        const val TICK = 250L
        const val MIN_REGEN_MS = 15_000L   // don't start (re)writing a break with less time left than this
        const val FADE_MS = 1_500L
    }
}
