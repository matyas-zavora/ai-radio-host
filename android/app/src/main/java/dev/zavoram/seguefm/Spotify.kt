package dev.zavoram.seguefm

import android.content.ComponentName
import android.content.Context
import android.media.MediaMetadata
import android.media.session.MediaController
import android.media.session.MediaSessionManager
import android.media.session.PlaybackState
import android.os.SystemClock

/** Spotify through its media session: what plays, what's next, pause and play. */
class Spotify(private val ctx: Context) {
    private val sessions = ctx.getSystemService(MediaSessionManager::class.java)

    /** null: Spotify isn't running (or we don't have notification access). */
    fun controller(): MediaController? = try {
        sessions.getActiveSessions(ComponentName(ctx, MediaListener::class.java))
            .firstOrNull { it.packageName == PACKAGE }
    } catch (e: SecurityException) {
        null
    }

    fun hasAccess(): Boolean = try {
        sessions.getActiveSessions(ComponentName(ctx, MediaListener::class.java)); true
    } catch (e: SecurityException) {
        false
    }

    fun state(): PlayerState? {
        val c = controller() ?: return null
        val m = c.metadata ?: return null
        val st = c.playbackState ?: return null
        val title = m.getString(MediaMetadata.METADATA_KEY_TITLE) ?: return null
        val playing = st.state == PlaybackState.STATE_PLAYING
        // The position is only reported on changes; extrapolate while playing.
        val pos = st.position + if (playing)
            ((SystemClock.elapsedRealtime() - st.lastPositionUpdateTime) * st.playbackSpeed).toLong() else 0
        val q = c.queue.orEmpty()
        val i = q.indexOfFirst { it.queueId == st.activeQueueItemId }
        val next = q.getOrNull(i + 1)?.description?.let { d ->
            d.title?.toString()?.let { Track(it, artists(d.subtitle?.toString())) }
        }.takeIf { i >= 0 }
        return PlayerState(
            Track(title, artists(m.getString(MediaMetadata.METADATA_KEY_ARTIST)),
                  m.getString(MediaMetadata.METADATA_KEY_ALBUM) ?: ""),
            pos, m.getLong(MediaMetadata.METADATA_KEY_DURATION), playing, next)
    }

    fun pause() = controller()?.transportControls?.pause()
    fun play() = controller()?.transportControls?.play()
    fun seekTo(ms: Long) = controller()?.transportControls?.seekTo(ms)

    companion object {
        const val PACKAGE = "com.spotify.music"

        // shortcut: Spotify joins artists with ", ", so "Tyler, The Creator" splits in two;
        // fix if the media session ever gives them separately.
        fun artists(s: String?) = s.orEmpty().split(", ").filter { it.isNotBlank() }
    }
}
