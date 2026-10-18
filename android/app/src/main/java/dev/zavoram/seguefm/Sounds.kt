package dev.zavoram.seguefm

import android.content.Context
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt

/** Mono 16-bit sound, as floats in -1..1. */
class Pcm(val rate: Int, val x: FloatArray)

/**
 * The jingle mode's sounds (port of audio.py's jingles and beds.py): the same files as the PC
 * app, packed into the APK from radiohost/sounds.
 */
object Sounds {
    private val BUILT_IN = mapOf("start" to listOf("chime.wav", "sweep.wav"), "end" to listOf("sting.wav"))
    private const val LEAD = 1.0f
    private const val TAIL = 2.0f   // seconds of music before the first word and after the last
    private val last = mutableMapOf<String, String>()

    /** An asset as a file (MediaPlayer and the mixer want one); copied once. */
    fun file(ctx: Context, asset: String): File {
        val f = File(ctx.cacheDir, "sounds/$asset")
        if (!f.exists()) {
            f.parentFile!!.mkdirs()
            val tmp = File(f.path + ".tmp")
            ctx.assets.open(asset).use { i -> tmp.outputStream().use { i.copyTo(it) } }
            tmp.renameTo(f)
        }
        return f
    }

    /** Station IDs ship for Segue FM only. shortcut: the PC makes them for other names with its
     *  own synth (station_id.py); port it if custom names should have them on the phone too. */
    fun stationIds(ctx: Context, s: Settings): List<String> {
        if (s.stationName.trim().lowercase() !in listOf("", "segue fm")) return emptyList()
        return ctx.assets.list("station-id").orEmpty().filter { it.startsWith("${s.language}-") }.map { "station-id/$it" }
    }

    /** A random sound for the start or end of the break, not the same as last time if there's a choice. */
    fun pick(ctx: Context, setting: String, which: String, s: Settings, log: (String) -> Unit): File? {
        if (setting == "none") return null
        var choices = BUILT_IN.getValue(which)
        if (setting == "station-id") {
            val ids = stationIds(ctx, s)
            if (ids.isEmpty()) log("No station IDs for \"${s.stationName}\" on the phone; using the built-in sound")
            else choices = ids
        }
        val pool = if (choices.size > 1) choices.filter { it != last[which] } else choices
        return pool.random().also { last[which] = it }.let { file(ctx, it) }
    }

    /** A music bed under the host: in a beat before the first word, a little lower while the
     *  host speaks, fading out after the last word. Rewrites the voice clip in place. */
    fun mixBed(ctx: Context, voiceFile: File, levelPercent: Int): String {
        val beds = ctx.assets.list("beds").orEmpty().sorted()
        val name = (if (beds.size > 1) beds.filter { it != last["bed"] } else beds).random().also { last["bed"] = it }
        val voice = read(voiceFile)
        val loop = resample(read(file(ctx, "beds/$name")), voice.rate)
        val r = voice.rate
        val lead = (LEAD * r).toInt()
        val total = lead + voice.x.size + (TAIL * r).toInt()
        val vpad = FloatArray(total).also { voice.x.copyInto(it, lead) }
        val env = envelope(vpad, r)
        val envMax = env.max().takeIf { it > 0 } ?: 1f
        val peak = voice.x.maxOf { abs(it) }.takeIf { it > 0 } ?: 1f
        val end = (lead + voice.x.size).toFloat() / r
        val mix = FloatArray(total) { i ->
            val t = i.toFloat() / r
            val shape = min(1f, t / 0.6f) * (1 - (t - end) / TAIL).coerceIn(0f, 1f)
            vpad[i] + loop.x[i % loop.x.size] * shape * levelPercent / 100f * peak * (1 - 0.4f * env[i] / envMax)
        }
        val m = mix.maxOf { abs(it) }
        if (m > 0.99f) for (i in mix.indices) mix[i] *= 0.99f / m
        write(voiceFile, Pcm(r, mix))
        return name.removeSuffix(".wav")
    }

    /** How loud the voice is, smoothed (10 ms frames, ~0.3 s moving average), per sample. */
    private fun envelope(x: FloatArray, rate: Int): FloatArray {
        val fr = rate / 100
        val frames = FloatArray((x.size + fr - 1) / fr) { f ->
            var sum = 0f
            val a = f * fr; val b = min(x.size, a + fr)
            for (i in a until b) sum += x[i] * x[i]
            sqrt(sum / fr)
        }
        val smooth = FloatArray(frames.size) { f ->
            var sum = 0f
            for (j in max(0, f - 15) until min(frames.size, f + 15)) sum += frames[j]
            sum / 30
        }
        return FloatArray(x.size) { smooth[min(it / fr, smooth.size - 1)] }
    }

    private fun resample(p: Pcm, rate: Int): Pcm {
        if (p.rate == rate) return p
        val n = (p.x.size.toLong() * rate / p.rate).toInt()
        return Pcm(rate, FloatArray(n) { i ->
            val pos = i.toDouble() * p.rate / rate
            val a = pos.toInt().coerceAtMost(p.x.size - 1)
            val b = min(a + 1, p.x.size - 1)
            (p.x[a] + (p.x[b] - p.x[a]) * (pos - a)).toFloat()
        })
    }

    /** 16-bit PCM WAV (what both voices write), any channel count, mixed down to mono. */
    fun read(f: File): Pcm {
        val b = ByteBuffer.wrap(f.readBytes()).order(ByteOrder.LITTLE_ENDIAN)
        require(b.remaining() > 12 && b.getInt(0) == 0x46464952) { "${f.name}: not a WAV file" }   // "RIFF"
        var pos = 12
        var rate = 0; var ch = 1; var bits = 16
        while (pos + 8 <= b.limit()) {
            val id = String(ByteArray(4) { b.get(pos + it) })
            var size = b.getInt(pos + 4)
            if (id == "fmt ") { ch = b.getShort(pos + 10).toInt(); rate = b.getInt(pos + 12); bits = b.getShort(pos + 22).toInt() }
            if (id == "data") {
                require(bits == 16 && rate > 0) { "${f.name}: only 16-bit WAV is supported" }
                // a voice engine that streams may leave the size at 0 or too big: take what's there
                if (size <= 0 || pos + 8 + size > b.limit()) size = b.limit() - pos - 8
                val frames = size / 2 / ch
                return Pcm(rate, FloatArray(frames) { i ->
                    var sum = 0f
                    for (c in 0 until ch) sum += b.getShort(pos + 8 + (i * ch + c) * 2) / 32768f
                    sum / ch
                })
            }
            pos += 8 + size + (size and 1)
        }
        throw IllegalArgumentException("${f.name}: no sound data")
    }

    fun write(f: File, p: Pcm) {
        val b = ByteBuffer.allocate(44 + p.x.size * 2).order(ByteOrder.LITTLE_ENDIAN)
        b.putInt(0x46464952).putInt(36 + p.x.size * 2).putInt(0x45564157)   // RIFF, size, WAVE
        b.putInt(0x20746d66).putInt(16).putShort(1).putShort(1).putInt(p.rate).putInt(p.rate * 2)
            .putShort(2).putShort(16)                                        // fmt: PCM mono 16-bit
        b.putInt(0x61746164).putInt(p.x.size * 2)                            // data
        for (v in p.x) b.putShort((v.coerceIn(-1f, 1f) * 32767).toInt().toShort())
        f.writeBytes(b.array())
    }
}
