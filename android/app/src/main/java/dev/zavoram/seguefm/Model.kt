package dev.zavoram.seguefm

import java.text.Normalizer

/** A song as Spotify's media session reports it. Never sent to the AI (see Script.kt). */
data class Track(val title: String, val artists: List<String>, val album: String = "") {
    fun sameAs(o: Track?) = o != null && norm(title) == norm(o.title) &&
        norm(artists.firstOrNull() ?: "") == norm(o.artists.firstOrNull() ?: "")

    override fun toString() = "${artists.joinToString()} – $title"
}

data class PlayerState(
    val track: Track,
    val positionMs: Long,
    val durationMs: Long,
    val playing: Boolean,
    val next: Track?,           // from Spotify's own play queue
) {
    val remainingMs get() = durationMs - positionMs
}

fun norm(s: String): String =
    Normalizer.normalize(s, Normalizer.Form.NFKD).replace(Regex("\\p{M}"), "")
        .lowercase().filter { it.isLetterOrDigit() }

fun fmt(ms: Long): String = "%d:%02d".format(ms.coerceAtLeast(0) / 60000, ms.coerceAtLeast(0) / 1000 % 60)
