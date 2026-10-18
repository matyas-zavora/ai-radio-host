package dev.zavoram.seguefm

import android.content.Context
import android.media.MediaMetadataRetriever
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import java.io.File
import java.util.Locale
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** Something that turns a script into a sound file. */
interface Speaker {
    val name: String
    fun synthesize(text: String, out: File): File
    fun shutdown() {}
}

/** Android's own text-to-speech, rendered to a file so the break is ready before the song ends. */
class Voice(ctx: Context, language: String) : Speaker {
    private val ready = CountDownLatch(1)
    private var ok = false
    private val done = mutableMapOf<String, CountDownLatch>()
    private val tts: TextToSpeech = TextToSpeech(ctx) { status ->
        ok = status == TextToSpeech.SUCCESS
        ready.countDown()
    }

    init {
        tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(id: String) {}
            override fun onDone(id: String) { synchronized(done) { done.remove(id) }?.countDown() }
            @Deprecated("old API") override fun onError(id: String) { onDone(id) }
        })
        Thread {
            if (ready.await(10, TimeUnit.SECONDS) && ok) tts.language = Locale.forLanguageTag(language)
        }.start()
    }

    override val name = "phone voice"

    /** Blocks until the file is written (call from a worker thread). */
    override fun synthesize(text: String, out: File): File {
        if (!ready.await(10, TimeUnit.SECONDS) || !ok) throw ScriptError("no text-to-speech engine on this phone")
        val id = out.name
        val latch = CountDownLatch(1)
        synchronized(done) { done[id] = latch }
        if (tts.synthesizeToFile(text, null, out, id) != TextToSpeech.SUCCESS)
            throw ScriptError("text-to-speech failed")
        if (!latch.await(60, TimeUnit.SECONDS) || out.length() == 0L)
            throw ScriptError("text-to-speech took too long")
        return out
    }

    override fun shutdown() = tts.shutdown()

    companion object {
        fun seconds(f: File): Double = MediaMetadataRetriever().run {
            try {
                setDataSource(f.path)
                (extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0) / 1000.0
            } finally {
                release()
            }
        }
    }
}
