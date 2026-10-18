package dev.zavoram.seguefm

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.Notes
import androidx.compose.material.icons.outlined.BarChart
import androidx.compose.material.icons.outlined.Celebration
import androidx.compose.material.icons.outlined.Explore
import androidx.compose.material.icons.outlined.GraphicEq
import androidx.compose.material.icons.outlined.Mic
import androidx.compose.material.icons.outlined.Radio
import androidx.compose.material.icons.outlined.SmartToy
import androidx.compose.material.icons.outlined.SwapHoriz
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp

/** After the setup: a tour of what the app can do, or straight to the radio. */
@Composable
fun TourOffer(take: () -> Unit, later: () -> Unit) {
    Surface(Modifier.fillMaxSize()) {
        Column(Modifier.safeDrawingPadding().padding(32.dp), horizontalAlignment = Alignment.CenterHorizontally,
               verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically)) {
            Box(Modifier.size(96.dp).background(MaterialTheme.colorScheme.primaryContainer, CircleShape), contentAlignment = Alignment.Center) {
                Icon(Icons.Outlined.Explore, null, Modifier.size(48.dp), tint = MaterialTheme.colorScheme.onPrimaryContainer)
            }
            Text("You're all set", style = MaterialTheme.typography.headlineSmall)
            Text("Segue FM has a lot you can make your own: hosts, voices, jingles, how often the host talks. " +
                 "A quick tour shows where everything is. It takes about a minute.",
                 style = MaterialTheme.typography.bodyLarge, textAlign = TextAlign.Center,
                 color = MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.height(8.dp))
            Button(take, Modifier.fillMaxWidth().height(52.dp)) { Text("Show me around") }
            TextButton(later) { Text("Maybe later") }
            Text("The tour is in Settings → Help whenever you want it.", style = MaterialTheme.typography.bodySmall,
                 color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

/** What each part of the app does, one page per area, with the real controls: what you set here sticks. */
@Composable
fun Tour(a: MainActivity, done: () -> Unit) = Walkthrough(8, "Start listening", done, swipe = false) { page ->
    when (page) {
        0 -> Area(Icons.Outlined.Radio, "On Air", "The main screen") {
            Item("The sign", "Grey OFF, green READY while it waits for the next break, red ON AIR while the host talks. " +
                             "Under it: songs to go, then a countdown.")
            Item("Break after this song", "Want the host now? The next break comes after this song, whatever the count.")
            Item("Breaks", "Every break since going on air, with the script. Tap ▶ to hear one again.")
            Item("Tip", "Everything on the next pages can be changed later in the Host and Settings tabs.")
        }
        1 -> Area(Icons.Outlined.Mic, "Hosts", "Host tab") {
            Item("More than one host", "Each has a name, a personality and a voice. The personality is plain words: " +
                                       "\"an upbeat morning host who loves a pun\" is enough. Tap a host to put them on the mic.")
            Section { HostsControls(a) }
            HostEditor(a, a.s.host, RadioService.running != null)
        }
        2 -> Area(Icons.Outlined.GraphicEq, "Voices", "Host tab → Voice") {
            Item("Phone voice", "Free and offline, but robotic. Google voices sound natural and are free up to a " +
                                "monthly limit the app keeps an eye on; if Google fails, the phone's voice takes over.")
            Section("${a.s.host.name.ifEmpty { "This host" }}'s voice") { VoiceControls(a) }
        }
        3 -> Area(Icons.Outlined.SwapHoriz, "Rotation and station", "Host tab") {
            Item("Rotate hosts", "Hosts take turns, in the list's order. Handovers happen on air, with a goodbye and a hello.")
            Section { RotationControls(a) }
            Item("Station name", "The host mentions it now and then. Leave it empty for no station.")
            Section { StationControls(a) }
        }
        4 -> Area(Icons.Outlined.Celebration, "Breaks", "Settings tab → Breaks") {
            Item("Transitions", "Pause stops the music, Talk over lowers it under the host, Jingle sounds like a real " +
                                "station. Songs you skip before 30 seconds don't count.")
            Section { BreakControls(a) }
        }
        5 -> Area(Icons.Outlined.SmartToy, "Script writer", "Settings tab → Script writer") {
            Item("Model", "Sonnet is the all-rounder, Haiku is cheaper and quicker, Opus writes best and costs most. " +
                          "Higher effort thinks longer before writing.")
            Section { WriterControls(a) }
            Item("Facts only", "The host uses facts from Wikipedia and MusicBrainz, never made-up trivia, and the AI " +
                               "never sees what you listen to: song names are filled in on the phone.")
        }
        6 -> Area(Icons.Outlined.BarChart, "Stats and Log", "Stats and Log tabs") {
            Item("Stats", "Breaks per day, each host's time on the mic, how many breaks played, and what the AI " +
                          "costs, per break and per month. Kept only on this phone.")
            Item("Log", "Every step the station takes. If something doesn't work, the answer is usually there.")
        }
        else -> Area(Icons.AutoMirrored.Outlined.Notes, "Help is in Settings", "Settings tab, at the bottom") {
            Item("Help", "This tour and the setup, any time.")
            Item("Get in touch", "Report a bug or suggest an idea on GitHub. Copy system info adds what a bug report needs.")
            Section {
                Settings.rev.intValue
                Line("Check for updates when the app opens", "The app tells you when a new version is out") {
                    androidx.compose.material3.Switch(a.s.checkUpdates, { a.s.checkUpdates = it })
                }
            }
        }
    }
}

@Composable
private fun Area(icon: ImageVector, title: String, where: String, items: @Composable ColumnScope.() -> Unit) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 28.dp),
           verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Spacer(Modifier.height(8.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(56.dp).background(MaterialTheme.colorScheme.primaryContainer, CircleShape), contentAlignment = Alignment.Center) {
                Icon(icon, null, Modifier.size(28.dp), tint = MaterialTheme.colorScheme.onPrimaryContainer)
            }
            Spacer(Modifier.width(16.dp))
            Column {
                Text(title, style = MaterialTheme.typography.headlineSmall)
                Text(where, style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary)
            }
        }
        Spacer(Modifier.height(4.dp))
        items()
    }
}

@Composable
private fun Item(term: String, text: String) = Text(buildAnnotatedString {
    withStyle(SpanStyle(fontWeight = FontWeight.SemiBold)) { append(term) }
    append("  ")
    append(text)
}, style = MaterialTheme.typography.bodyLarge, modifier = Modifier.fillMaxWidth())
