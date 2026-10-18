package dev.zavoram.seguefm

import com.anthropic.client.okhttp.AnthropicOkHttpClient
import com.anthropic.errors.AnthropicServiceException
import com.anthropic.models.messages.MessageCreateParams
import com.anthropic.models.messages.OutputConfig
import com.anthropic.models.messages.StopReason
import java.text.Normalizer
import java.time.Duration
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale

class ScriptError(msg: String) : Exception(msg)

data class Usage(val model: String, val input: Long, val output: Long, val cost: Double)

/**
 * The host's talk break, written by Claude (port of script.py).
 * The model never receives Spotify data: it gets facts from Wikipedia/MusicBrainz and writes
 * {song}/{artist} placeholders that are filled in here, locally. Spotify's terms forbid
 * feeding Spotify content (including metadata) into AI models.
 */
class ScriptWriter(private val s: Settings) {
    private val lang = s.language
    private val rate = WORDS_PER_SECOND[lang] ?: 2.4
    val maxWords = (s.maxSeconds * rate).toInt()
    val system = buildString {
        append(SYSTEM_TEMPLATE
            .replace("{personality}", s.personality)
            .replace("{name_line}", if (s.host.name.isNotBlank()) " Your on-air name is ${s.host.name}. " +
                "Mention it now and then, about every third break, never in every one." else "")
            .replace("{language}", LANGUAGES[lang] ?: "English")
            .replace("{min_words}", (s.minSeconds * rate).toInt().toString())
            .replace("{max_words}", maxWords.toString())
            .replace("{min_s}", s.minSeconds.toString()).replace("{max_s}", s.maxSeconds.toString())
            .replace("{station_rule}", if (s.stationName.isBlank()) ", any station name," else ","))
        if (s.stationName.isNotBlank())
            append("- The station is called ${s.stationName}. Say its name only when the prompt has a STATION section.\n")
        if (s.transition == "duck")
            append("- You talk over the music: the previous song fades out under your voice, and the next " +
                   "song starts quietly underneath about halfway through. Keep one continuous flow and name " +
                   "the next song in the second half, like a DJ talking over an intro.\n")
    }
    private val client = AnthropicOkHttpClient.builder()
        .apiKey(s.claudeKey)
        .apply { if (s.workspaceId.isNotBlank()) putHeader("anthropic-workspace-id", s.workspaceId) }
        .timeout(Duration.ofSeconds(30))
        .maxRetries(2)
        .build()
    var usage: Usage? = null
        private set

    fun write(next: Track, facts: List<String>, previous: Track?, station: Boolean, clock: Boolean,
              kind: String = "", otherHost: String = ""): String {
        val user = buildPrompt(facts, previous != null, LocalDateTime.now(), station, clock, kind, otherHost)
        var text = claude(user).trim('"', '“', '”', '„').trim()
        if (text.isEmpty()) throw ScriptError("Claude returned no text")
        text = fill(text, next, previous)
        val words = text.split(Regex("\\s+")).size
        if (words > (maxWords + if (kind.isEmpty()) 0 else 10) * 1.4) throw ScriptError("script too long ($words words, max $maxWords)")
        return text
    }

    private fun claude(user: String): String {
        val params = MessageCreateParams.builder()
            .model(s.model)
            .maxTokens(4000L)
            .system(system)
            .addUserMessage(user)
            .apply {
                if (!s.model.startsWith("claude-haiku-4-5") && !s.model.startsWith("claude-sonnet-4-5"))
                    outputConfig(OutputConfig.builder().effort(OutputConfig.Effort.of(s.effort)).build())
            }
            .build()
        val r = try {
            client.messages().create(params)
        } catch (e: AnthropicServiceException) {
            throw ScriptError("Anthropic API error ${e.statusCode()}: ${e.message}")
        } catch (e: Exception) {
            throw ScriptError("Anthropic API unreachable: ${e.message}")
        }
        val u = r.usage()
        val price = PRICES[s.model]
        usage = Usage(s.model, u.inputTokens(), u.outputTokens(),
                      price?.let { (u.inputTokens() * it.first + u.outputTokens() * it.second) / 1e6 } ?: 0.0)
        if (r.stopReason().orElse(null) != StopReason.END_TURN)
            throw ScriptError("Claude stopped with ${r.stopReason().orElse(null)}")
        return r.content().mapNotNull { it.text().orElse(null)?.text() }.joinToString(" ").trim()
    }

    /** Put the real names into the placeholders, locally. */
    fun fill(text: String, next: Track, previous: Track?): String {
        val values = mutableMapOf("song" to Facts.baseTitle(next.title), "artist" to joinArtists(next.artists))
        if (previous != null) {
            values["prev_song"] = Facts.baseTitle(previous.title)
            values["prev_artist"] = joinArtists(previous.artists)
        }
        val spoken = values.mapValues { speakable(it.value) }
        // check before filling: a real title may contain braces, e.g. "{Intro}"
        for (m in PLACEHOLDER.findAll(text)) {
            if ((m.groupValues[1]).lowercase() !in spoken)
                throw ScriptError("unknown placeholder left in script: ${m.value}")
        }
        return PLACEHOLDER.replace(text) { spoken.getValue(it.groupValues[1].lowercase()) }
    }

    /** The first two, like a DJ says them: five collaborators read out is a mouthful. */
    private fun joinArtists(a: List<String>) =
        a.filter { it.isNotBlank() }.distinct().take(2).joinToString(" ${AND[lang] ?: "and"} ")

    companion object {
        val LANGUAGES = mapOf("en" to "English", "cs" to "Czech")
        val WORDS_PER_SECOND = mapOf("en" to 2.5, "cs" to 2.2)
        val AND = mapOf("en" to "and", "cs" to "a")
        // USD per million tokens (input, output)
        val PRICES = mapOf("claude-sonnet-5" to (2.0 to 10.0), "claude-haiku-4-5" to (1.0 to 5.0),
                           "claude-opus-5" to (5.0 to 25.0))
        private val PLACEHOLDER = Regex("\\{\\s*(song|artist|prev_song|prev_artist)\\s*\\}|\\{(\\w+)\\}",
                                        RegexOption.IGNORE_CASE)
        private val WORD = Regex("\\p{L}+")

        fun buildPrompt(facts: List<String>, hasPrevious: Boolean, now: LocalDateTime,
                        station: Boolean, clock: Boolean, kind: String = "", otherHost: String = ""): String {
            val h = now.hour
            val part = when { h < 5 -> "night"; h < 12 -> "morning"; h < 17 -> "afternoon"; h < 22 -> "evening"; else -> "night" }
            val parts = mutableListOf(
                "LOCAL TIME\n${now.format(DateTimeFormatter.ofPattern("EEEE HH:mm", Locale.ENGLISH))} ($part). " +
                    if (clock) "You may greet the listener by the time of day or mention the time. Match this, " +
                        "even if your personality describes another time of day: keep the personality's " +
                        "style, not its clock."
                    else "Don't mention the time, the day or the time of day in this break, and don't " +
                        "greet the listener with it (no \"good morning\"): you did that recently.",
                "NEXT SONG\nRefer to it as {song} by {artist}.")
            if (hasPrevious) parts += "SONG THAT JUST FINISHED\nYou may mention it in passing as {prev_song} " +
                "by {prev_artist}. Say nothing else about it."
            parts += "FACTS ABOUT THE NEXT SONG (from Wikipedia and MusicBrainz)\n" +
                if (facts.isEmpty()) "(none)" else facts.joinToString("\n") { "- $it" }
            if (kind == "farewell") parts += "YOUR LAST BREAK\nYour shift is over: this is your last break. " +
                "Introduce the next song as usual and say goodbye to the listener and hand over to " +
                "${otherHost.ifEmpty { "the next host" }}, who takes over the mic after this song. " +
                "You may go up to 10 words over the usual length."
            else if (kind == "arrival") parts += "YOUR FIRST BREAK\nYou just came into the studio and take " +
                "over the mic from ${otherHost.ifEmpty { "the previous host" }}. Greet the listener, introduce " +
                "yourself (by your on-air name, if you have one), and introduce the next song. " +
                "You may go up to 10 words over the usual length."
            if (station) parts += "STATION\nWork the station's name in naturally in this break " +
                "(\"You're listening to ...\")."
            parts += "Write the talk break now."
            return parts.joinToString("\n\n")
        }

        /** "COULD BE WRONG" -> "Could Be Wrong": voices spell out capitals letter by letter. */
        fun speakable(name: String): String {
            fun word(w: String) = w == w.uppercase() && w != w.lowercase() &&
                Normalizer.normalize(w, Normalizer.Form.NFD).any { it in "AEIOUY" }
            val words = WORD.findAll(name).map { it.value }.toList()
            if (words.none { word(it) && it.length >= 4 }) return name
            val whole = name == name.uppercase()
            return WORD.replace(name) { m ->
                val w = m.value
                if (word(w) && (whole || w.length >= 4)) w.lowercase().replaceFirstChar { it.titlecase() } else w
            }
        }

        private const val SYSTEM_TEMPLATE = """You are the voice of a personal radio show. Persona: {personality}.{name_line}

Between songs you do a short talk break that introduces the NEXT song, the way a charismatic radio host would: a bit of personality, a smooth transition, then the song and artist name.

You are not told the song's name directly. Write {song} where its title goes and {artist} where the artist's name goes; they are replaced with the real names before you are heard. Name the next song and its artist once each, using these placeholders, not the names from the facts, so nothing is said twice.

Rules:
- Speak {language}. Song titles, artist and album names stay as they are. Put the placeholders where a name can stand unchanged (no grammatical endings attached).
- Length: {min_words}-{max_words} words ({min_s}-{max_s} seconds spoken). Never longer.
- Use ONLY the facts listed in the FACTS section. Never add trivia, dates, chart positions, awards, band members, anecdotes or anything else from your own memory, even if you are sure it is true.
- If FACTS is empty, keep it a simple, warm introduction of the song and artist, with no factual claims at all.
- The listener is alone with their own playlist. Don't mention callers, advertising{station_rule} or the weather.
- Output only the words to be spoken: plain text, no quotes, no stage directions, no emojis, no markdown, no lists.
"""
    }
}
