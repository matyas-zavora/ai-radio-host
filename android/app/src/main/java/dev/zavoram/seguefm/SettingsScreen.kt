package dev.zavoram.seguefm

import android.content.Intent
import android.os.Build
import android.content.ClipboardManager
import android.content.ClipData
import android.net.Uri
import android.provider.Settings as AndroidSettings
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.RestartAlt
import androidx.compose.material.icons.outlined.Explore
import androidx.compose.material3.IconButton
import androidx.compose.material.icons.outlined.ContentCopy
import androidx.compose.material.icons.automirrored.outlined.OpenInNew
import androidx.compose.material.icons.outlined.BatteryAlert
import androidx.compose.material.icons.outlined.NotificationsActive
import androidx.compose.material.icons.outlined.QrCodeScanner
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.MenuAnchorType
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp

@Composable
fun SettingsScreen(a: MainActivity, pad: PaddingValues) {
    Settings.rev.intValue
    val s = a.s
    Page("Settings", pad) {
        if (RadioService.running != null) Text("Changes take effect when you go on air again.",
            style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.primary)
        Section("Breaks") { BreakControls(a) }
        Section("Script writer", "The AI that writes what the host says") { WriterControls(a) }
        Section("Accounts", "Kept in this app's private storage") {
            Line("Import from PC", "Settings → Accounts → Send to phone on the PC, then scan") {
                FilledTonalButton(a::importFromPc) { Icon(Icons.Outlined.QrCodeScanner, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)); Text("Scan") }
            }
            Secret("Claude API key", s.claudeKey) { s.claudeKey = it }
            var ws by remember(s.workspaceId) { mutableStateOf(s.workspaceId) }
            OutlinedTextField(ws, { ws = it; s.workspaceId = it.trim() }, Modifier.fillMaxWidth(), singleLine = true,
                              label = { Text("Workspace ID (only if the key needs one)") })
            Line("Google voices", if (s.hasGoogle) "Set up · ${s.googleEmail.substringBefore('@')}" else "Not set up: scan the PC's second code") {
                if (s.hasGoogle) OutlinedButton({ s.googleEmail = ""; s.googleKey = "" }) { Text("Remove") }
            }
            if (s.hasGoogle) Line("Use the phone's voice if Google fails", "Otherwise that break is skipped") {
                Switch(s.googleFallback, { s.googleFallback = it })
            }
        }
        Section("Phone") {
            Line("Notification access", if (a.access) "Allowed: Segue FM can see and pause Spotify" else "Needed to see what Spotify plays") {
                OutlinedButton({ a.startActivity(Intent(AndroidSettings.ACTION_NOTIFICATION_LISTENER_SETTINGS)) }) {
                    Icon(Icons.Outlined.NotificationsActive, null, Modifier.size(18.dp))
                }
            }
            Line("Battery", "Set Segue FM to Unrestricted, so the phone doesn't stop it with the screen off") {
                OutlinedButton({
                    a.startActivity(Intent(AndroidSettings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${a.packageName}")))
                }) { Icon(Icons.Outlined.BatteryAlert, null, Modifier.size(18.dp)) }
            }
        }
        Section("Updates") {
            Line("Segue FM ${a.version}", "You pick the music. It does the talking.")
            Line("Check for updates when the app opens", "Asks GitHub for the latest release") {
                Switch(s.checkUpdates, { s.checkUpdates = it })
            }
            OutlinedButton({ a.checkForUpdate(tell = true) }) { Text("Check now") }
        }
        Section("Help") {
            Line("Take the tour", "What every tab and option does, in a minute") {
                IconButton({ a.touring.value = true }) { Icon(Icons.Outlined.Explore, "Take the tour") }
            }
            Line("Run the setup again", "Notification access, importing from the PC, battery") {
                IconButton({ s.tutorialDone = false }) { Icon(Icons.Outlined.RestartAlt, "Run the setup again") }
            }
        }
        Section("Get in touch", "Bug reports and ideas go through GitHub") {
            CONTACT_LINKS.forEach { (title, sub, url) ->
                Line(title, sub) {
                    IconButton({ a.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) }) {
                        Icon(Icons.AutoMirrored.Outlined.OpenInNew, title)
                    }
                }
            }
            Line("Copy system info", "App, Android and phone versions, to paste into a bug report") {
                IconButton({
                    a.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("System info", systemInfo(a)))
                    a.toast("Copied")
                }) { Icon(Icons.Outlined.ContentCopy, "Copy") }
            }
        }
        Section("Credits") {
            CREDITS.forEach { (t, sub) -> Line(t, sub) }
            Text("Free and open source (MIT license)", style = MaterialTheme.typography.bodySmall,
                 color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

private const val REPO = "https://github.com/matyas-zavora/ai-radio-host"
// the same as the PC app's Contact tab (gui.py)
private val CONTACT_LINKS = listOf(
    Triple("Project page", "Source code, documentation and news", REPO),
    Triple("Report a bug", "Something doesn't work? Tell me on GitHub", "$REPO/issues/new?template=bug_report.yml"),
    Triple("Suggest an idea", "Share it in Discussions, where others can upvote it", "$REPO/discussions/new?category=ideas"),
    Triple("Releases", "Latest releases and what's new", "$REPO/releases"),
)
private val CREDITS = listOf(
    "Made with" to "Vibecoded: designed by Matyáš Závora, code written by Claude (Claude Code)",
    "Facts" to "Wikipedia and MusicBrainz",
    "Voices" to "Google Cloud Text-to-Speech and the phone's own voice",
    "Scripts" to "Claude by Anthropic",
    "Music" to "Spotify. Not affiliated with or endorsed by Spotify",
)

/** No keys, no song names: what a bug report needs. */
private fun systemInfo(a: MainActivity) = with(a.s) {
    listOf("Segue FM ${a.version} (Android app)",
           "Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT}), ${Build.MANUFACTURER} ${Build.MODEL}",
           "Transition: $transition, script writer: $model ($effort), language: $language",
           "Voice: ${voice.ifEmpty { "phone voice" }}, Google voices: ${if (hasGoogle) "set up" else "not set up"}",
           "Hosts: ${hosts.size}, rotation: ${if (rotation) "every $rotationMinutes min" else "off"}",
           "Spotify: ${a.packageManager.runCatching { getPackageInfo(Spotify.PACKAGE, 0).versionName }.getOrNull() ?: "not installed"}",
           "Notification access: ${if (a.access) "yes" else "no"}").joinToString("\n")
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun Choice(label: String, options: List<Pair<String, String>>, value: String, set: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    ExposedDropdownMenuBox(open, { open = it }) {
        OutlinedTextField(options.find { it.first == value }?.second ?: value, {}, readOnly = true, label = { Text(label) },
                          trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(open) },
                          modifier = Modifier.fillMaxWidth().menuAnchor(MenuAnchorType.PrimaryNotEditable))
        ExposedDropdownMenu(open, { open = false }) {
            options.forEach { (k, l) -> DropdownMenuItem({ Text(l) }, { set(k); open = false }) }
        }
    }
}

/** A key: hidden, saved as you type. */
@Composable
private fun Secret(label: String, value: String, set: (String) -> Unit) {
    var v by remember(value) { mutableStateOf(value) }
    OutlinedTextField(v, { v = it; set(it.trim()) }, Modifier.fillMaxWidth(), singleLine = true, label = { Text(label) },
                      visualTransformation = PasswordVisualTransformation(),
                      keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
}
