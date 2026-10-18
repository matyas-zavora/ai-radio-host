package dev.zavoram.seguefm

import android.app.Activity
import android.content.ComponentName
import android.content.Intent
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaMetadata
import android.media.session.MediaController
import android.media.session.MediaSessionManager
import android.media.session.PlaybackState
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.util.Locale

/**
 * Spike: can the phone see what Spotify plays, pause/play it, and make it quieter
 * (or pause) while a voice talks? Everything else comes after this works.
 */
class MainActivity : Activity() {
    private val ui = Handler(Looper.getMainLooper())
    private lateinit var status: TextView
    private lateinit var log: TextView
    private var tts: TextToSpeech? = null
    private var ttsReady = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(40, 40, 40, 40) }
        status = TextView(this).apply { textSize = 16f }
        log = TextView(this).apply { textSize = 13f; setPadding(0, 30, 0, 0) }
        fun button(text: String, action: () -> Unit) =
            box.addView(Button(this).apply { this.text = text; setOnClickListener { action() } })

        box.addView(TextView(this).apply { text = "Segue FM: phone test"; textSize = 22f })
        button("1. Allow notification access") {
            startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
        }
        box.addView(status)
        button("Pause Spotify") { spotify()?.transportControls?.pause(); note("pause sent") }
        button("Play Spotify") { spotify()?.transportControls?.play(); note("play sent") }
        button("Talk over the music (duck)") { talk(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK) }
        button("Talk in a pause") { talk(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT) }
        box.addView(log)
        setContentView(ScrollView(this).apply { addView(box) })

        tts = TextToSpeech(this) { ok ->
            ttsReady = ok == TextToSpeech.SUCCESS
            note(if (ttsReady) "voice ready" else "no text-to-speech engine")
        }
        ui.post(object : Runnable {
            override fun run() { refresh(); ui.postDelayed(this, 1000) }
        })
    }

    override fun onDestroy() {
        tts?.shutdown()
        super.onDestroy()
    }

    private fun note(s: String) {
        log.text = "${java.text.SimpleDateFormat("HH:mm:ss", Locale.ROOT).format(java.util.Date())}  $s\n${log.text}"
    }

    private fun sessions(): List<MediaController>? = try {
        getSystemService(MediaSessionManager::class.java)
            .getActiveSessions(ComponentName(this, MediaListener::class.java))
    } catch (e: SecurityException) {
        null   // notification access not granted yet
    }

    private fun spotify(): MediaController? =
        sessions()?.firstOrNull { it.packageName == "com.spotify.music" }

    private fun refresh() {
        val all = sessions()
        if (all == null) {
            status.text = "No notification access yet: tap 1."
            return
        }
        val c = spotify()
        if (c == null) {
            status.text = "Spotify isn't playing anything (other players: ${all.joinToString { it.packageName }.ifEmpty { "none" }})"
            return
        }
        val m = c.metadata
        val st = c.playbackState
        val pos = st?.let {   // the position is only reported on changes; extrapolate while playing
            it.position + if (it.state == PlaybackState.STATE_PLAYING)
                ((android.os.SystemClock.elapsedRealtime() - it.lastPositionUpdateTime) * it.playbackSpeed).toLong() else 0
        } ?: 0
        val dur = m?.getLong(MediaMetadata.METADATA_KEY_DURATION) ?: 0
        status.text = buildString {
            append(if (st?.state == PlaybackState.STATE_PLAYING) "▶ " else "⏸ ")
            append(m?.getString(MediaMetadata.METADATA_KEY_TITLE) ?: "?")
            append("\n").append(m?.getString(MediaMetadata.METADATA_KEY_ARTIST) ?: "?")
            append("\n${fmt(pos)} / ${fmt(dur)}")
            val q = c.queue.orEmpty()
            val i = q.indexOfFirst { it.queueId == st?.activeQueueItemId }
            val next = q.getOrNull(i + 1)?.description
            append("\n\nNext (from Spotify's queue): ${next?.title ?: "?"} – ${next?.subtitle ?: ""}")
            append("\n(queue ${q.size} items, playing #${i + 1})")
        }
    }

    private fun fmt(ms: Long) = "%d:%02d".format(ms / 60000, ms / 1000 % 60)

    private fun talk(focus: Int) {
        if (!ttsReady) return note("voice not ready")
        val am = getSystemService(AudioManager::class.java)
        val attrs = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()
        val req = AudioFocusRequest.Builder(focus).setAudioAttributes(attrs)
            .setWillPauseWhenDucked(false).build()
        val got = am.requestAudioFocus(req)
        note("audio focus ${if (got == AudioManager.AUDIOFOCUS_REQUEST_GRANTED) "granted" else "refused ($got)"}")
        tts!!.setAudioAttributes(attrs)
        tts!!.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(id: String?) {}
            override fun onDone(id: String?) {
                am.abandonAudioFocusRequest(req)
                ui.post { note("done, focus given back") }
            }
            @Deprecated("old API") override fun onError(id: String?) { am.abandonAudioFocusRequest(req) }
        })
        tts!!.speak("You're listening to Segue FM. This is a test of talking over your music, " +
                    "and the song should come back right after.", TextToSpeech.QUEUE_FLUSH, null, "test")
    }
}
