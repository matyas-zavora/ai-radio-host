package dev.zavoram.seguefm

import android.app.Activity
import android.net.Uri
import android.util.Base64
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/**
 * Settings and keys from the PC app (Settings → Accounts → Send to phone; see phone.py).
 * The QR code has the PC's address, a one-time token and an AES-256 key; the data itself
 * comes over the local network, encrypted with that key.
 */
object PcImport {
    /** Google's scanner: its own camera screen, so this app needs no camera permission. */
    fun scan(activity: Activity, done: (String) -> Unit, failed: (String) -> Unit) {
        GmsBarcodeScanning.getClient(activity, GmsBarcodeScannerOptions.Builder()
            .setBarcodeFormats(Barcode.FORMAT_QR_CODE).build())
            .startScan()
            .addOnSuccessListener { done(it.rawValue.orEmpty()) }
            .addOnCanceledListener { failed("Scan cancelled") }
            .addOnFailureListener { failed("Scanner unavailable: ${it.message}") }
    }

    /** Fetch, decrypt and save. Call from a worker thread; returns what changed, for a message. */
    fun apply(qr: String, s: Settings): String {
        val uri = Uri.parse(qr)
        if (uri.scheme != "seguefm" || uri.host != "import") throw IllegalArgumentException("That's not a Segue FM code")
        val addr = uri.getQueryParameter("a") ?: throw IllegalArgumentException("The code has no address")
        val token = uri.getQueryParameter("t").orEmpty()
        val key = Base64.decode(uri.getQueryParameter("k").orEmpty(), Base64.URL_SAFE or Base64.NO_PADDING)
        val c = URL("http://$addr/$token").openConnection() as HttpURLConnection
        c.connectTimeout = 5000; c.readTimeout = 10000
        val body = try {
            if (c.responseCode != 200) throw IllegalStateException(
                "The PC said no (${c.responseCode}): the code was used or has expired. Make a new one.")
            c.inputStream.readBytes()
        } catch (e: java.io.IOException) {
            throw IllegalStateException("Can't reach the PC at $addr. Are both on the same Wi‑Fi?")
        } finally {
            c.disconnect()
        }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, body, 0, 12))
        val d = JSONObject(String(cipher.doFinal(body, 12, body.size - 12)))
        fun str(k: String, set: (String) -> Unit) = d.optString(k).takeIf { it.isNotEmpty() }?.let(set)
        str("claude_key") { s.claudeKey = it }
        s.workspaceId = d.optString("workspace_id")
        str("google_key") { s.googleKey = it }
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
            if (d.optString("google_key").isNotEmpty()) append(", Google key")
            append(", ${s.hostName.ifEmpty { "the host" }}, ${s.stationName.ifEmpty { "no station name" }}")
        }
    }
}
