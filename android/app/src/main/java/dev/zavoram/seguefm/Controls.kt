package dev.zavoram.seguefm

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings as AndroidSettings
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.OpenInNew
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.BatteryAlert
import androidx.compose.material.icons.outlined.ContentCopy
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.Explore
import androidx.compose.material.icons.outlined.Mic
import androidx.compose.material.icons.outlined.NotificationsActive
import androidx.compose.material.icons.outlined.QrCodeScanner
import androidx.compose.material.icons.outlined.RestartAlt
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ListItem
import androidx.compose.material3.ListItemDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.MenuAnchorType
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp

// The settings' controls, shared by the Host and Settings tabs and the tour.

/** The saved hosts: tap one to put them on the mic (on air: hand over); add and delete. */
@Composable
fun HostsControls(a: MainActivity) {
    Settings.rev.intValue
    val s = a.s
    val st = RadioService.running
    var adding by remember { mutableStateOf(false) }
    var deleting by remember { mutableStateOf<String?>(null) }
    Column {
        s.hosts.forEach { h ->
            val onMic = h.name == s.hostName
            val next = st?.handoverTo == h.name
            ListItem(
                headlineContent = { Text(h.name.ifEmpty { "Unnamed host" }) },
                supportingContent = { Text(when { onMic -> "On the mic"; next -> "Takes over after the next break"
                                                  else -> voiceLabel(s, h) }) },
                leadingContent = { RadioButton(onMic || next, null) },
                trailingContent = { if (onMic) Icon(Icons.Outlined.Mic, null, tint = MaterialTheme.colorScheme.primary) },
                colors = ListItemDefaults.colors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow),
                modifier = Modifier.clickable {
                    if (st != null) st.requestHandover(h.name) else s.hostName = h.name
                    a.refresh()
                })
        }
    }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton({ adding = true }) { Icon(Icons.Outlined.Add, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)); Text("New host") }
        if (s.hosts.size > 1 && st == null) TextButton({ deleting = s.hostName }) {
            Icon(Icons.Outlined.Delete, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)); Text("Delete ${s.host.name.ifEmpty { "host" }}")
        }
    }
    if (adding) NewHostDialog(a) { adding = false }
    deleting?.let { name ->
        AlertDialog({ deleting = null }, confirmButton = {
        TextButton({ runCatching { s.deleteHost(name) }.onFailure { a.toast(it.message ?: "$it") }; deleting = null }) { Text("Delete") }
    }, dismissButton = { TextButton({ deleting = null }) { Text("Cancel") } },
        title = { Text("Delete ${name.ifEmpty { "this host" }}?") }, text = { Text("Their name, personality and voices are deleted.") })
    }
}

/** The voice of the host on the mic, in the current language. */
@Composable
fun VoiceControls(a: MainActivity) {
    Settings.rev.intValue
    val s = a.s
    val st = RadioService.running
    val current = s.host.voices[s.language].orEmpty()
    fun pick(v: String) = s.saveHost(s.host.name, s.host.copy(voices = s.host.voices + (s.language to v)))
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        FilterChip(current.isEmpty() || !s.hasGoogle, { pick("") }, { Text("Phone voice") })
    }
    if (!s.hasGoogle) Text("For Google's natural voices, scan the PC's second code (Send to phone → Google voices).",
                           style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    else listOf("Male" to GoogleVoice.MALE, "Female" to GoogleVoice.FEMALE).forEach { (label, names) ->
        Text(label, style = MaterialTheme.typography.labelLarge)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            names.forEach { n ->
                val v = GoogleVoice.voiceName(s.language, n)
                FilterChip(current == v, { pick(v) }, { Text(n) })
            }
        }
    }
    if (st != null) Text("A new voice starts with the next host change or when you go on air again.",
                         style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
}

/** Hosts taking turns. */
@Composable
fun RotationControls(a: MainActivity) {
    Settings.rev.intValue
    val s = a.s
    Line("Rotate hosts", if (s.hosts.size < 2) "Needs two hosts or more" else null) {
        Switch(s.rotation, { s.rotation = it }, enabled = s.hosts.size >= 2)
    }
    if (s.rotation) {
        Text("Each host's time on the mic: ${s.rotationMinutes} min", style = MaterialTheme.typography.bodyMedium)
        Slider(s.rotationMinutes.toFloat(), { s.rotationMinutes = it.toInt() }, valueRange = 5f..180f, steps = 34)
    }
}

/** The station's name and how often the host says it. */
@Composable
fun StationControls(a: MainActivity) {
    Settings.rev.intValue
    val s = a.s
    var name by remember(s.stationName) { mutableStateOf(s.stationName) }
    OutlinedTextField(name, { name = it; s.stationName = it.trim() }, Modifier.fillMaxWidth(),
                      label = { Text("Station name (optional)") }, singleLine = true,
                      supportingText = { Text("The host mentions it now and then") })
    if (s.stationName.isNotBlank()) {
        Text("Say the name every ${s.stationEvery.let { if (it == 1) "break" else "$it breaks" }}",
             style = MaterialTheme.typography.bodyMedium)
        Slider(s.stationEvery.toFloat(), { s.stationEvery = it.toInt() }, valueRange = 1f..10f, steps = 8)
    }
}

/** How often the host talks and how the music makes room. */
@Composable
fun BreakControls(a: MainActivity) {
    Settings.rev.intValue
    val s = a.s
    Text("A break every ${s.everyN.songs()}", style = MaterialTheme.typography.bodyLarge)
    Slider(s.everyN.toFloat(), { s.everyN = it.toInt() }, valueRange = 1f..10f, steps = 8)
    Text("Transition", style = MaterialTheme.typography.bodyLarge)
    val modes = listOf("pause" to "Pause", "duck" to "Talk over", "jingle" to "Jingle")
    SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
        modes.forEachIndexed { i, (key, label) ->
            SegmentedButton(s.transition == key, { s.transition = key }, SegmentedButtonDefaults.itemShape(i, modes.size)) { Text(label) }
        }
    }
    Text(when (s.transition) {
        "duck" -> "The music gets quieter and the host talks over the end of the song."
        "jingle" -> "A jingle, the host over a music bed, a sting: like a real station."
        else -> "The music pauses while the host talks."
    }, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    if (s.transition == "jingle") {
        Line("Fade", "The song fades out before the break and the next one in after") {
            Switch(s.jingleFade, { s.jingleFade = it })
        }
        val sounds = listOf("" to "Built-in", "station-id" to "Station ID", "none" to "None")
        Choice("Before the host", sounds, s.jingleStart) { s.jingleStart = it }
        Choice("After the host", sounds, s.jingleEnd) { s.jingleEnd = it }
        if ("station-id" in listOf(s.jingleStart, s.jingleEnd) && Sounds.stationIds(a, s).isEmpty())
            Text("Station IDs ship for Segue FM; with another name the built-in sound plays.",
                 style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Line("Music under the host") { Switch(s.bed != "none", { s.bed = if (it) "" else "none" }) }
        if (s.bed != "none") {
            Text("Its volume: ${s.bedLevel} %", style = MaterialTheme.typography.bodyMedium)
            Slider(s.bedLevel.toFloat(), { s.bedLevel = it.toInt() }, valueRange = 4f..40f)
        }
    }
    Text("With Spotify's Crossfade or Automix on, songs end early and the break comes at the start " +
         "of the next song. For breaks at the end of a song, turn both off in Spotify → Settings → Playback.",
         style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    Text("Voice volume: ${s.voiceVolume} %", style = MaterialTheme.typography.bodyLarge)
    Slider(s.voiceVolume.toFloat(), { s.voiceVolume = it.toInt() }, valueRange = 20f..100f)
}

/** The AI that writes the breaks. */
@Composable
fun WriterControls(a: MainActivity) {
    Settings.rev.intValue
    val s = a.s
    Choice("Model", listOf("claude-sonnet-5" to "Claude Sonnet 5", "claude-opus-5" to "Claude Opus 5",
                           "claude-haiku-4-5" to "Claude Haiku 4.5"), s.model) { s.model = it }
    if (!s.model.startsWith("claude-haiku-4-5"))
        Choice("Effort", listOf("low" to "Low", "medium" to "Medium", "high" to "High"), s.effort) { s.effort = it }
    Choice("Language", ScriptWriter.LANGUAGES.toList(), s.language) { s.language = it }
}

