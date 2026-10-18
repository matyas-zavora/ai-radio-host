package dev.zavoram.seguefm

import android.app.Activity
import android.net.Uri
import android.util.Base64
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import org.json.JSONObject
import java.math.BigInteger
import java.security.KeyFactory
import java.security.spec.RSAPrivateCrtKeySpec
import java.util.zip.InflaterInputStream
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/**
 * Settings and the Claude key from the PC app (Settings → Accounts → Send to phone; see phone.py),
 * and the Google voices key from its second code.
 * Everything is in the QR code itself: zlib-compressed JSON, AES-GCM with a key both apps have,
 * base64url. shortcut: the key is in the open-source code, so this only hides the data from a
 * casual scan; use a PIN-derived key if that ever matters.
 */
object PcImport {
    /** The same in phone.py. */
    private val KEY = "864ac473f983065e3818991cdeeb503a47b6e235c37a22ab76c3ea577b81f566".chunked(2).map { it.toInt(16).toByte() }.toByteArray()

    /** Google's scanner: its own camera screen, so this app needs no camera permission. */
    fun scan(activity: Activity, done: (String) -> Unit, failed: (String) -> Unit) {
        GmsBarcodeScanning.getClient(activity, GmsBarcodeScannerOptions.Builder()
            .setBarcodeFormats(Barcode.FORMAT_QR_CODE).build())
            .startScan()
            .addOnSuccessListener { done(it.rawValue.orEmpty()) }
            .addOnCanceledListener { failed("Scan cancelled") }
            .addOnFailureListener { failed("Scanner unavailable: ${it.message}") }
    }

    /** The whole RSA key (PKCS#8) from its two primes, which is all the code carries (phone.py). */
    fun rsaKey(pq: ByteArray): ByteArray {
        val half = pq.size / 2
        val p = BigInteger(1, pq.copyOfRange(0, half))
        val q = BigInteger(1, pq.copyOfRange(half, pq.size))
        val e = BigInteger.valueOf(65537)
        val d = e.modInverse((p - BigInteger.ONE) * (q - BigInteger.ONE))
        val spec = RSAPrivateCrtKeySpec(p * q, e, d, p, q, d.mod(p - BigInteger.ONE), d.mod(q - BigInteger.ONE), q.modInverse(p))
        return KeyFactory.getInstance("RSA").generatePrivate(spec).encoded
    }

    /** Unpack and save; returns what was imported, for a message. */
    fun apply(qr: String, s: Settings): String {
        val uri = Uri.parse(qr)
        val packed = uri.getQueryParameter("e")
        if (uri.scheme != "seguefm" || uri.host != "import" || packed == null)
            throw IllegalArgumentException("That's not a Segue FM code")
        val sealed = Base64.decode(packed, Base64.URL_SAFE or Base64.NO_PADDING or Base64.NO_WRAP)
        val zipped = Cipher.getInstance("AES/GCM/NoPadding").run {
            init(Cipher.DECRYPT_MODE, SecretKeySpec(KEY, "AES"), GCMParameterSpec(128, sealed, 0, 12))
            doFinal(sealed, 12, sealed.size - 12)
        }
        val d = JSONObject(String(InflaterInputStream(zipped.inputStream()).readBytes()))
        if (d.has("google_pq")) {   // the second code: the Google voices key
            s.googleKey = Base64.encodeToString(rsaKey(Base64.decode(d.getString("google_pq"), Base64.DEFAULT)), Base64.NO_WRAP)
            s.googleEmail = d.getString("google_email")
            return "Imported from the PC: the Google voices key"
        }
        fun str(k: String, set: (String) -> Unit) = d.optString(k).takeIf { it.isNotEmpty() }?.let(set)
        str("claude_key") { s.claudeKey = it }
        s.workspaceId = d.optString("workspace_id")
        str("model") { s.model = it }
        str("effort") { s.effort = it }
        str("language") { s.language = it }
        d.optJSONArray("hosts")?.let { a ->
            s.hosts = (0 until a.length()).map { i ->
                val o = a.getJSONObject(i)
                val v = o.optJSONObject("voices") ?: JSONObject()
                Host(o.getString("name"), o.getString("personality"), v.keys().asSequence().associateWith { v.getString(it) })
            }
        } ?: run { s.hosts = listOf(Host(d.optString("host_name"), d.optString("personality", Settings.DEFAULT_PERSONALITY))) }
        s.hostName = d.optString("host_name")
        s.stationName = d.optString("station")
        if (d.has("station_every")) s.stationEvery = d.getInt("station_every")
        if (d.has("every_n")) s.everyN = d.getInt("every_n")
        str("transition") { s.transition = if (it in listOf("pause", "duck", "jingle")) it else "pause" }
        if (d.has("jingle_fade")) s.jingleFade = d.getBoolean("jingle_fade")
        if (d.has("jingle_start")) s.jingleStart = d.getString("jingle_start")
        if (d.has("jingle_end")) s.jingleEnd = d.getString("jingle_end")
        if (d.has("bed")) s.bed = d.getString("bed")
        if (d.has("bed_level")) s.bedLevel = d.getInt("bed_level")
        if (d.has("rotation")) s.rotation = d.getBoolean("rotation")
        if (d.has("rotation_minutes")) s.rotationMinutes = d.getInt("rotation_minutes")
        val n = s.hosts.size
        return "Imported from the PC: Claude key, $n host${if (n != 1) "s" else ""}, " +
            s.stationName.ifEmpty { "no station name" } + if (s.hasGoogle) "" else ". Scan the Google voices code too for the natural voices."
    }
}
