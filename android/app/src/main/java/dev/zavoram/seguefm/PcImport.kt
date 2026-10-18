package dev.zavoram.seguefm

import android.app.Activity
import android.net.Uri
import android.util.Base64
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import org.json.JSONObject
import java.util.zip.InflaterInputStream
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/**
 * Settings and the Claude key from the PC app (Settings → Accounts → Send to phone; see phone.py).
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
        fun str(k: String, set: (String) -> Unit) = d.optString(k).takeIf { it.isNotEmpty() }?.let(set)
        str("claude_key") { s.claudeKey = it }
        s.workspaceId = d.optString("workspace_id")
        str("model") { s.model = it }
        str("effort") { s.effort = it }
        str("language") { s.language = it }
        s.hostName = d.optString("host_name")
        str("personality") { s.personality = it }
        s.stationName = d.optString("station")
        if (d.has("station_every")) s.stationEvery = d.getInt("station_every")
        if (d.has("every_n")) s.everyN = d.getInt("every_n")
        // shortcut: jingle breaks aren't on the phone yet, so they become a plain pause
        str("transition") { s.transition = if (it == "duck") "duck" else "pause" }
        return buildString {
            append("Imported from the PC: Claude key")
            append(", ${s.hostName.ifEmpty { "the host" }}, ${s.stationName.ifEmpty { "no station name" }}")
        }
    }
}
