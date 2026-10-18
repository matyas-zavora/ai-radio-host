package dev.zavoram.seguefm

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material.icons.outlined.Mic
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.ListItem
import androidx.compose.material3.ListItemDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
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
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun HostScreen(a: MainActivity, pad: PaddingValues) {
    a.tick.intValue; Settings.rev.intValue
    val s = a.s
    val st = RadioService.running
    var adding by remember { mutableStateOf(false) }
    var deleting by remember { mutableStateOf<String?>(null) }
    Page("Host", pad) {
        Section("Hosts", if (st == null) "Each host has their own name, personality and voice. Tap one to put them on the mic."
                         else "On air: the host you pick says goodbye in the next break and hands over.") {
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
        }
        HostEditor(a, s.host, st != null)
        Section("Voice", "${s.host.name.ifEmpty { "This host" }} in ${ScriptWriter.LANGUAGES[s.language]}") {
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
        Section("Rotation", "Hosts take turns, in the order above") {
            Line("Rotate hosts", if (s.hosts.size < 2) "Needs two hosts or more" else null) {
                Switch(s.rotation, { s.rotation = it }, enabled = s.hosts.size >= 2)
            }
            if (s.rotation) {
                Text("Each host's time on the mic: ${s.rotationMinutes} min", style = MaterialTheme.typography.bodyMedium)
                Slider(s.rotationMinutes.toFloat(), { s.rotationMinutes = it.toInt() }, valueRange = 5f..180f, steps = 34)
            }
        }
        Section("Station") {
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
    }
    if (adding) NewHostDialog(a) { adding = false }
    deleting?.let { name ->
        AlertDialog({ deleting = null }, confirmButton = {
            TextButton({ runCatching { s.deleteHost(name) }.onFailure { a.toast(it.message ?: "$it") }; deleting = null }) { Text("Delete") }
        }, dismissButton = { TextButton({ deleting = null }) { Text("Cancel") } },
            title = { Text("Delete ${name.ifEmpty { "this host" }}?") }, text = { Text("Their name, personality and voices are deleted.") })
    }
}

private fun voiceLabel(s: Settings, h: Host) =
    h.voices[s.language]?.takeIf { it.isNotEmpty() && s.hasGoogle }?.substringAfterLast('-') ?: "Phone voice"

/** Name and personality of the host on the mic; saved with a button, so a half-typed name never renames. */
@Composable
private fun HostEditor(a: MainActivity, h: Host, onAir: Boolean) {
    var name by remember(h.name) { mutableStateOf(h.name) }
    var personality by remember(h.name, h.personality) { mutableStateOf(h.personality) }
    Section("On the mic") {
        OutlinedTextField(name, { name = it }, Modifier.fillMaxWidth(), label = { Text("Name (optional)") }, singleLine = true)
        OutlinedTextField(personality, { personality = it }, Modifier.fillMaxWidth(), label = { Text("Personality") },
                          minLines = 3, supportingText = { Text("Who they are and how they talk") })
        if (name.trim() != h.name || personality.trim() != h.personality) Row {
            Spacer(Modifier.weight(1f))
            TextButton({ name = h.name; personality = h.personality }) { Text("Undo") }
            Button({
                runCatching { a.s.saveHost(h.name, h.copy(name = name.trim(), personality = personality.trim().ifEmpty { Settings.DEFAULT_PERSONALITY })) }
                    .onSuccess { if (onAir) a.toast("Saved. It takes effect when you go on air again.") }
                    .onFailure { a.toast(it.message ?: "$it") }
            }) { Text("Save") }
        }
    }
}

@Composable
private fun NewHostDialog(a: MainActivity, close: () -> Unit) {
    var name by remember { mutableStateOf("") }
    var personality by remember { mutableStateOf("") }
    AlertDialog(close, title = { Text("New host") }, text = {
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(name, { name = it }, label = { Text("Name") }, singleLine = true)
            OutlinedTextField(personality, { personality = it }, label = { Text("Personality") }, minLines = 3,
                              placeholder = { Text("an upbeat morning host who loves a good pun") })
        }
    }, confirmButton = {
        TextButton({
            runCatching {
                require(name.isNotBlank()) { "Give the new host a name." }
                a.s.addHost(Host(name.trim(), personality.trim().ifEmpty { Settings.DEFAULT_PERSONALITY }), RadioService.running == null)
            }.onSuccess { close() }.onFailure { a.toast(it.message ?: "$it") }
        }) { Text("Add") }
    }, dismissButton = { TextButton(close) { Text("Cancel") } })
}
