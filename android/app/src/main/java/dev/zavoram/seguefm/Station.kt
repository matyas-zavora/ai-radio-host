package dev.zavoram.seguefm

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaPlayer
import android.os.SystemClock
import android.util.Log
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.Future

/** A break, ready to play. */
class Break(val next: Track, val script: String, val audio: File, val seconds: Double,
            val host: String, val kind: String, val time: String)

/** Everything about the break that follows the current song. */
class Plan(val forTrack: Track) {
    var next: Track? = null
    var gen: Future<Break>? = null
    var cancelled: String? = null
    var done = false
    var kind: String? = null      // "" | "farewell" | "arrival", fixed at the first generation
    var otherHost = ""            // farewell: who takes over; arrival: who handed over
    var wanted: String? = null    // the requested handover when the kind was decided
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
    @Volatile private var writer = ScriptWriter(s)
    @Volatile private var speaker = makeSpeaker(ctx, s, log)
    private val oldSpeakers = mutableListOf<Speaker>()   // shut down when going off air
    private val pool = Executors.newFixedThreadPool(2)
    private val audio = ctx.getSystemService(AudioManager::class.java)

    @Volatile var stopped = false
    @Volatile var lastState: PlayerState? = null
    @Volatile var talking: Track? = null
    @Volatile var talkEndsAt = 0L                 // SystemClock.elapsedRealtime() when the host stops
    @Volatile var forceBreak = false              // "break after this song", from the app
    @Volatile var handoverTo: String? = null      // host picked in the app while on air
    @Volatile var counter = 0
        private set
    @Volatile var plan: Plan? = null
        private set
    /** Every break written since going on air, newest first (the On Air screen lists them). */
    val history = ArrayDeque<Break>()

    private var cur: Track? = null
    private var curPlaying = false
    /** A ready break whose song started early or after a skip: it plays once that song really plays. */
    private var late: Plan? = null
    private var curMaxPos = 0L
    private var curCounted = false
    private var breaksWritten = 0
    private var clockHour = ""
    private var arrivingFrom: String? = null     // set after a handover until the arrival break plays
    private var onMicSince = SystemClock.elapsedRealtime()
    private var airSince = SystemClock.elapsedRealtime()

    private val jingle get() = s.transition == "jingle"
    private val jingleFade get() = jingle && s.jingleFade

    fun run() {
        log("On air: ${s.host.name.ifEmpty { "the host" }}, a break every ${s.everyN} song" +
            "${if (s.everyN != 1) "s" else ""}, ${s.transition}, ${speaker.name}")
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
        recordAir()
        pool.shutdownNow()
        speaker.shutdown()
        oldSpeakers.forEach { it.shutdown() }
        log("Off air.")
    }

    /** A break comes after this song anyway (the counter got there, and it wasn't skipped). */
    val breakDue get() = counter + 1 >= s.everyN && plan?.cancelled == null

    fun requestBreak() {
        forceBreak = true
        log("Break requested for the end of this song")
    }

    /** `name` takes over after a farewell break; picking the host on the mic cancels it. */
    fun requestHandover(name: String) {
        handoverTo = name.takeIf { it != s.hostName }
        log(handoverTo?.let { "${it.ifEmpty { "Unnamed host" }} takes over after the next break" }
            ?: "Handover cancelled: ${name.ifEmpty { "the host" }} stays on the mic")
    }

    /** For the app: what happens next, in a few words. */
    fun status(): String {
        talking?.let { return "Introducing $it" }
        if (lastState == null) return "Waiting for Spotify"
        if (!forceBreak && counter + 1 < s.everyN) return "Songs to go before the next break"
        val p = plan
        if (p?.cancelled != null) return "Skipped: ${p.cancelled}"
        return when {
            p == null || p.done -> "Break after this song"
            p.next == null -> "Break after this song · reading the queue"
            p.ready == null -> "Break after this song · writing it"
            p.kind == "farewell" -> "Break ready · a farewell, ${p.otherHost.ifEmpty { "the next host" }} takes over"
            else -> "Break ready"
        }
    }

    /** The sign's timer: the host's time left, songs to go, the countdown to the break, or "skipped". */
    fun timer(): String {
        if (talking != null) return fmt(talkRemainingMs)
        val st = lastState ?: return ""
        if (!forceBreak && counter + 1 < s.everyN) return (s.everyN - counter - 1).songs()
        val p = plan
        if (p?.cancelled != null) return "skipped"
        if (p?.done == true) return ""
        val lead = when {
            s.transition == "duck" -> ((p?.ready?.seconds ?: s.maxSeconds.toDouble()) * 500).toLong() + FADE_MS
            jingleFade -> fadeLeadMs()
            else -> s.leadMs
        }
        return fmt(st.remainingMs - lead)
    }

    val talkRemainingMs get() = if (talking != null) maxOf(0, talkEndsAt - SystemClock.elapsedRealtime()) else 0

    private fun tick() {
        val st = spotify.state()
        lastState = st
        if (st == null) return
        if (!st.track.sameAs(cur)) onTrackChange(st) else curMaxPos = maxOf(curMaxPos, st.positionMs)
        curPlaying = st.playing
        late?.let { p ->
            when {
                !st.track.sameAs(p.next) || st.positionMs >= LATE_BREAK_MS ->
                    { late = null; cancel(p, "${st.track} didn't start in time for the break", "music") }
                st.playing -> { late = null; breakNow(p, p.ready!!, duck = false, late = true); return }
                else -> return   // Spotify is still loading the song
            }
        }

        if (counter + 1 < s.everyN && !forceBreak) return   // no break after this song
        val p = plan ?: Plan(st.track).also { plan = it; log("Break due after this song (${st.track})") }
        if (p.done || p.cancelled != null) return
        followHandover(p, st)

        p.gen?.let { g ->
            if (g.isDone && !g.isCancelled && runCatching { g.get() }.isFailure) {
                val e = runCatching { g.get() }.exceptionOrNull()?.cause
                return cancel(p, "making the break failed: ${e?.message ?: e}", "error")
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
        if (jingleFade && rem <= fadeLeadMs()) return breakNow(p, brk, duck = false, fade = true)
        if (rem <= s.leadMs) breakNow(p, brk, duck = false)
    }

    /** Jingle mode: the fade ends a little before the usual pause point. */
    private fun fadeLeadMs() = s.leadMs + FADE_MS + JINGLE_MARGIN_MS

    private fun onTrackChange(st: PlayerState) {
        val prev = cur
        if (prev != null && !curCounted) {
            if (curMaxPos >= s.minPlayedSeconds * 1000L) counter++
            else log("Not counted: $prev (played only ${curMaxPos / 1000}s)")
        }
        val p = plan
        plan = null
        cur = st.track
        curMaxPos = st.positionMs
        curCounted = false
        log("Now playing: ${st.track} (${counter}/${s.everyN} toward the next break)")
        if (p == null || p.done || p.cancelled != null) return
        val brk = p.ready
        // Spotify's Crossfade and Automix end songs early, by a different amount each time, so the
        // pause before the end never comes: break at the start of the next song instead
        // after a skip Spotify reports "buffering" for a moment: the tick plays it once it's playing
        if (brk != null && st.track.sameAs(p.next) && curPlaying && st.positionMs < LATE_BREAK_MS) {
            log("The song changed before the end (skip, Crossfade or Automix): breaking at the start of ${st.track}")
            late = p
        } else cancel(p, if (p.next != null && !st.track.sameAs(p.next)) "${st.track} started instead of ${p.next}"
                         else "the song changed before the break", "music")
    }

    private fun prepare(p: Plan, next: Track, previous: Track) {
        p.next = next
        if (p.kind == null) decideKind(p)
        val kind = p.kind!!
        log("Up next: $next, preparing the ${if (kind.isEmpty()) "" else "$kind "}break")
        val other = p.otherHost
        p.gen = pool.submit<Break> { generate(next, previous, kind, other) }
    }

    fun cancel(p: Plan, reason: String, why: String) {
        if (p.cancelled == null) {
            p.cancelled = reason
            log("Skipping the break: $reason")
            Stats.record("skipped", "why" to why)
        }
    }

    private fun generate(next: Track, previous: Track, kind: String, otherHost: String): Break {
        val t0 = System.currentTimeMillis()
        val found = facts.find(next)
        val w = writer
        val script = w.write(next, found, previous, mentionStation(kind), mentionTime(kind), kind, otherHost)
        log("Script (${found.size} facts, ${script.split(' ').size} words): $script")
        w.usage?.let {
            log("Claude: ${it.input} in / ${it.output} out tokens, ~$%.4f".format(it.cost))
            Stats.record("made", "host" to s.host.name, "model" to it.model, "in" to it.input,
                         "out" to it.output, "cost" to it.cost, "tts" to speaker.name,
                         "chars" to script.length, "facts" to found.size)
        }
        val dir = File(ctx.cacheDir, "breaks").apply { mkdirs() }
        dir.listFiles()?.sortedBy { it.lastModified() }?.dropLast(10)?.forEach { it.delete() }   // keep the last 10
        val file = speaker.synthesize(script, File(dir, "break-${System.currentTimeMillis()}.wav"))
        if (jingle && s.bed != "none") {
            try {
                log("Music under the host: ${Sounds.mixBed(ctx, file, s.bedLevel)}")
            } catch (e: Exception) {   // a broken file: the host talks without music
                log("Couldn't add music under the host: ${e.message}")
            }
        }
        val seconds = Voice.seconds(file)
        log("Voice ready: %.1fs (%.1fs to prepare)".format(seconds, (System.currentTimeMillis() - t0) / 1000.0))
        val brk = Break(next, script, file, seconds, s.host.name, kind,
                        SimpleDateFormat("HH:mm", Locale.ROOT).format(Date()))
        synchronized(history) {
            history.addFirst(brk)
            while (history.size > 50) history.removeLast()
        }
        return brk
    }

    /** Counted here, not left to the AI: it writes each break without seeing the others.
     *  The first break, every Nth after it, and every farewell and arrival say the name. */
    private fun mentionStation(kind: String): Boolean {
        if (s.stationName.isBlank()) return false
        return breaksWritten++ % maxOf(1, s.stationEvery) == 0 || kind.isNotEmpty()
    }

    /** At most once an hour (and in every farewell and arrival), like a real time check. */
    private fun mentionTime(kind: String): Boolean {
        val hour = SimpleDateFormat("yyyy-MM-dd HH", Locale.ROOT).format(Date())
        if (kind.isEmpty() && hour == clockHour) return false
        clockHour = hour
        return true
    }

    // ---------- DJ rotation ----------

    private fun decideKind(p: Plan) {
        p.wanted = handoverTo
        val names = s.hosts.map { it.name }
        val (kind, other) = when {
            arrivingFrom != null -> "arrival" to arrivingFrom!!
            handoverTo != null && handoverTo in names -> "farewell" to handoverTo!!
            s.rotation && names.size >= 2 &&
                SystemClock.elapsedRealtime() - onMicSince >= s.rotationMinutes * 60_000L ->
                "farewell" to names[(names.indexOf(s.hostName) + 1) % names.size]
            else -> "" to ""
        }
        p.kind = kind
        p.otherHost = other
    }

    /** The handover was picked or changed after this break was written: rewrite it. */
    private fun followHandover(p: Plan, st: PlayerState) {
        if (p.kind == null || p.kind == "arrival" || p.wanted == handoverTo) return
        val next = p.next ?: return
        if (st.remainingMs > MIN_REGEN_MS) {
            log("Host change: rewriting the next break")
            p.gen?.cancel(true)
            decideKind(p)
            val kind = p.kind!!
            val other = p.otherHost
            p.gen = pool.submit<Break> { generate(next, p.forTrack, kind, other) }
        } else if (p.kind == "farewell") {   // it names the wrong host
            cancel(p, "the host change came too late to rewrite the farewell", "handover")
        } else {
            p.wanted = handoverTo   // too late: the farewell is the break after this one
        }
    }

    /** A farewell that played hands over; a skipped one is simply written again next time. */
    private fun afterBreak(p: Plan) {
        if (p.kind == "arrival") {
            arrivingFrom = null
            onMicSince = SystemClock.elapsedRealtime()   // the rotation timer starts now
        } else if (p.kind == "farewell") {
            handOver(p.otherHost)
        }
    }

    /** The next host takes the mic: their persona and voice, without going off air. */
    private fun handOver(name: String) {
        val old = s.hostName
        recordAir()
        s.hostName = name   // saved, so the app and a restart agree on who's on air
        writer = ScriptWriter(s)
        oldSpeakers += speaker
        speaker = makeSpeaker(ctx, s, log)
        onMicSince = SystemClock.elapsedRealtime()
        arrivingFrom = old
        handoverTo = null
        log("Rotation: ${old.ifEmpty { "the host" }} hands over to ${name.ifEmpty { "the next host" }} (${speaker.name})")
    }

    private fun recordAir() {
        val now = SystemClock.elapsedRealtime()
        Stats.record("air", "host" to s.host.name, "s" to (now - airSince) / 1000)
        airSince = now
    }

    // ---------- the break ----------

    /**
     * Audio focus does the work: Spotify pauses (pause and jingle modes) or gets quieter (duck mode)
     * while the host talks, and comes back by itself when the focus is given back. Jingle mode
     * with fades turns the music volume down before and up after (Android can't fade one app).
     */
    private fun breakNow(p: Plan, brk: Break, duck: Boolean, fade: Boolean = false, late: Boolean = false) {
        p.done = true
        forceBreak = false
        counter = 0
        if (!late) curCounted = true   // the ending song belongs to the cycle we just closed
        Stats.record("played", "host" to s.host.name, "type" to (p.kind ?: ""), "transition" to s.transition)
        val sounds = if (jingle) listOfNotNull(Sounds.pick(ctx, s.jingleStart, "start", s, log), brk.audio,
                                               Sounds.pick(ctx, s.jingleEnd, "end", s, log))
                     else listOf(brk.audio)
        log("ON AIR${if (duck) " over the music" else ""}: introducing ${brk.next}")
        val attrs = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()
        val focus = AudioFocusRequest.Builder(
            if (duck) AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK else AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
            .setAudioAttributes(attrs).setWillPauseWhenDucked(false).build()
        val volume = audio.getStreamVolume(AudioManager.STREAM_MUSIC)
        var pausedByUs = false
        talking = brk.next
        talkEndsAt = SystemClock.elapsedRealtime() + (sounds.sumOf { if (it == brk.audio) brk.seconds else Voice.seconds(it) } * 1000).toLong()
        try {
            if (fade) ramp(volume, 0, FADE_MS)
            audio.requestAudioFocus(focus)
            if (!duck) {
                Thread.sleep(300)
                if (spotify.state()?.playing == true) { spotify.pause(); pausedByUs = true }   // didn't pause for focus
                if (late) spotify.seekTo(0)   // the next song from its start, after the host
            }
            if (fade) setVolume(volume)   // Spotify is paused: the host at the normal volume
            for (f in sounds) if (!stopped) play(f, attrs)
        } finally {
            talking = null
            if (fade) setVolume(0)   // the next song comes in silent and fades up
            audio.abandonAudioFocusRequest(focus)
            try {
                if (!duck) {
                    Thread.sleep(if (fade) 800 else 1500)
                    if (pausedByUs || spotify.state()?.playing == false) spotify.play()
                }
                if (fade) ramp(0, volume, FADE_UP_MS)
            } finally {
                setVolume(volume)   // never leave the phone silent, whatever went wrong
            }
        }
        afterBreak(p)
    }

    private fun play(f: File, attrs: AudioAttributes) {
        val player = MediaPlayer()
        try {
            player.setAudioAttributes(attrs)
            player.setDataSource(f.path)
            player.prepare()
            val v = s.voiceVolume / 100f
            player.setVolume(v, v)
            player.start()
            while (player.isPlaying && !stopped) Thread.sleep(50)
        } finally {
            player.release()
        }
    }

    private fun setVolume(v: Int) = audio.setStreamVolume(AudioManager.STREAM_MUSIC, v, 0)

    private fun ramp(from: Int, to: Int, ms: Long) {
        val steps = maxOf(1, kotlin.math.abs(to - from))
        for (i in 1..steps) {
            Thread.sleep(ms / steps)
            setVolume(from + (to - from) * i / steps)
        }
    }

    companion object {
        private const val TAG = "SegueStation"
        const val TICK = 250L
        const val LATE_BREAK_MS = 4_000L   // missed the pause before the end? still break if the new song is this fresh
        const val MIN_REGEN_MS = 15_000L   // don't start (re)writing a break with less time left than this
        const val FADE_MS = 1_500L
        const val FADE_UP_MS = 3_000L
        const val JINGLE_MARGIN_MS = 700L  // jingle mode: the fade ends this much before the pause point
    }
}
