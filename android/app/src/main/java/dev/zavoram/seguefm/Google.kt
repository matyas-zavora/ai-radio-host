package dev.zavoram.seguefm

import android.content.Context
import android.util.Base64
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.security.KeyFactory
import java.security.Signature
import java.security.spec.PKCS8EncodedKeySpec
import java.time.LocalDate

/**
 * Google Cloud's natural voices (port of GoogleTTS in tts.py), over plain REST: the service
 * account signs its own sign-in token, so no Google library is needed. A monthly character
 * counter keeps this app inside the free tier.
 */
class GoogleVoice(ctx: Context, private val s: Settings, private val voice: String) : Speaker {
    private val prefs = ctx.getSharedPreferences("google_usage", Context.MODE_PRIVATE)
    override val name = "Google · ${voice.substringAfterLast('-')}"

    override fun synthesize(text: String, out: File): File {
        val month = LocalDate.now().toString().take(7)
        val used = prefs.getInt(month, 0)
        if (used + text.length > s.googleMonthlyChars)
            throw ScriptError("Google voices: this month's character budget is used up ($used/${s.googleMonthlyChars})")
        val body = JSONObject()
            .put("input", JSONObject().put("text", text))
            .put("voice", JSONObject().put("languageCode", voice.split('-').take(2).joinToString("-")).put("name", voice))
            .put("audioConfig", JSONObject().put("audioEncoding", "LINEAR16"))   // comes with a WAV header
        val r = post("https://texttospeech.googleapis.com/v1/text:synthesize", body.toString(),
                     "application/json", token())
        out.writeBytes(Base64.decode(JSONObject(r).getString("audioContent"), Base64.DEFAULT))
        prefs.edit().putInt(month, used + text.length).apply()
        return out
    }

    private fun token(): String = synchronized(Companion) {
        cached?.takeIf { it.second > System.currentTimeMillis() + 60_000 && it.third == s.googleEmail }?.let { return it.first }
        val now = System.currentTimeMillis() / 1000
        fun b64(b: ByteArray) = Base64.encodeToString(b, Base64.URL_SAFE or Base64.NO_PADDING or Base64.NO_WRAP)
        val claims = JSONObject().put("iss", s.googleEmail).put("scope", "https://www.googleapis.com/auth/cloud-platform")
            .put("aud", TOKEN_URL).put("iat", now).put("exp", now + 3600)
        val unsigned = b64("""{"alg":"RS256","typ":"JWT"}""".toByteArray()) + "." + b64(claims.toString().toByteArray())
        val key = KeyFactory.getInstance("RSA").generatePrivate(PKCS8EncodedKeySpec(Base64.decode(s.googleKey, Base64.DEFAULT)))
        val sig = Signature.getInstance("SHA256withRSA").run { initSign(key); update(unsigned.toByteArray()); sign() }
        val form = "grant_type=" + URLEncoder.encode("urn:ietf:params:oauth:grant-type:jwt-bearer", "UTF-8") +
            "&assertion=" + unsigned + "." + b64(sig)
        val r = JSONObject(post(TOKEN_URL, form, "application/x-www-form-urlencoded", null))
        val t = r.getString("access_token")
        cached = Triple(t, System.currentTimeMillis() + r.optLong("expires_in", 3600) * 1000, s.googleEmail)
        return t
    }

    private fun post(url: String, body: String, type: String, bearer: String?): String {
        val c = URL(url).openConnection() as HttpURLConnection
        try {
            c.requestMethod = "POST"
            c.connectTimeout = 10_000
            c.readTimeout = 20_000
            c.doOutput = true
            c.setRequestProperty("Content-Type", type)
            bearer?.let { c.setRequestProperty("Authorization", "Bearer $it") }
            c.outputStream.use { it.write(body.toByteArray()) }
            if (c.responseCode !in 200..299) {
                val err = c.errorStream?.bufferedReader()?.readText().orEmpty()
                val msg = runCatching { JSONObject(err).getJSONObject("error").optString("message") }
                    .getOrNull() ?: runCatching { JSONObject(err).optString("error_description") }.getOrNull()
                throw ScriptError("Google voices: HTTP ${c.responseCode} ${msg.orEmpty().take(200)}")
            }
            return c.inputStream.bufferedReader().readText()
        } finally {
            c.disconnect()
        }
    }

    companion object {
        private const val TOKEN_URL = "https://oauth2.googleapis.com/token"
        private var cached: Triple<String, Long, String>? = null   // token, expires (ms), account
        val LOCALES = mapOf("en" to "en-US", "cs" to "cs-CZ")
        // Chirp 3 HD voices exist for both en-US and cs-CZ under the same names (voices.py)
        val MALE = listOf("Achird", "Algenib", "Algieba", "Alnilam", "Charon", "Enceladus", "Fenrir",
            "Iapetus", "Orus", "Puck", "Rasalgethi", "Sadachbia", "Sadaltager", "Schedar", "Umbriel", "Zubenelgenubi")
        val FEMALE = listOf("Achernar", "Aoede", "Autonoe", "Callirrhoe", "Despina", "Erinome", "Gacrux",
            "Kore", "Laomedeia", "Leda", "Pulcherrima", "Sulafat", "Vindemiatrix", "Zephyr")

        fun voiceName(lang: String, short: String) = "${LOCALES[lang] ?: "en-US"}-Chirp3-HD-$short"
    }
}

/** Google first; the phone's own voice if Google fails (or nothing, and the break is skipped). */
class FallbackSpeaker(private val first: Speaker, private val second: Speaker?, private val log: (String) -> Unit) : Speaker {
    override val name get() = first.name
    override fun synthesize(text: String, out: File): File = try {
        first.synthesize(text, out)
    } catch (e: Exception) {
        if (second == null) throw e
        log("${e.message}; using the phone's voice for this break")
        second.synthesize(text, out)
    }
    override fun shutdown() { first.shutdown(); second?.shutdown() }
}

fun makeSpeaker(ctx: Context, s: Settings, log: (String) -> Unit): Speaker {
    val v = s.voice
    if (v.isEmpty()) return Voice(ctx, s.language)
    return FallbackSpeaker(GoogleVoice(ctx, s, v), if (s.googleFallback) Voice(ctx, s.language) else null, log)
}
