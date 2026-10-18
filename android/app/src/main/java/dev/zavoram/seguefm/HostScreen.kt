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
    Page("Host", pad) {
        Section("Hosts", if (st == null) "Each host has their own name, personality and voice. Tap one to put them on the mic."
                         else "On air: the host you pick says goodbye in the next break and hands over.") { HostsControls(a) }
        HostEditor(a, s.host, st != null)
        Section("Voice", "${s.host.name.ifEmpty { "This host" }} in ${ScriptWriter.LANGUAGES[s.language]}") { VoiceControls(a) }
        Section("Rotation", "Hosts take turns, in the order above") { RotationControls(a) }
        Section("Station") { StationControls(a) }
    }
}

fun voiceLabel(s: Settings, h: Host) =
    h.voices[s.language]?.takeIf { it.isNotEmpty() && s.hasGoogle }?.substringAfterLast('-') ?: "Phone voice"

/** Name and personality of the host on the mic; saved with a button, so a half-typed name never renames. */
@Composable
fun HostEditor(a: MainActivity, h: Host, onAir: Boolean) {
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
fun NewHostDialog(a: MainActivity, close: () -> Unit) {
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
