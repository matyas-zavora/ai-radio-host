package dev.zavoram.seguefm

import android.content.Intent
import android.net.Uri
import android.provider.Settings as AndroidSettings
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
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
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.BatteryAlert
import androidx.compose.material.icons.outlined.CheckCircle
import androidx.compose.material.icons.outlined.Mic
import androidx.compose.material.icons.outlined.NotificationsActive
import androidx.compose.material.icons.outlined.QrCodeScanner
import androidx.compose.material.icons.outlined.Radio
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.material3.Button
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch

/** First start: what the app does and the three things it needs, one page each. */
@Composable
fun Tutorial(a: MainActivity, done: () -> Unit) {
    a.tick.intValue; Settings.rev.intValue   // the ticks appear as soon as a step is done
    val s = a.s
    val pages = 5
    val pager = rememberPagerState { pages }
    val scope = rememberCoroutineScope()
    BackHandler(pager.currentPage > 0) { scope.launch { pager.animateScrollToPage(pager.currentPage - 1) } }
    Surface(Modifier.fillMaxSize()) {
        Column(Modifier.safeDrawingPadding()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Spacer(Modifier.weight(1f))
                TextButton(done) { Text("Skip") }
            }
            HorizontalPager(pager, Modifier.weight(1f)) { page ->
                when (page) {
                    0 -> Step(Icons.Outlined.Radio, "Your music, with a radio host",
                              "You pick the music in Spotify. Between the songs, an AI host introduces the next one, " +
                              "like on the radio: a few facts, a bit of personality, the station's name now and then.") {
                        Text("Takes about two minutes to set up.", color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    1 -> Step(Icons.Outlined.NotificationsActive, "Let it see what Spotify plays",
                              "Android calls this notification access. Segue FM uses it only to see the song, " +
                              "what's up next, and to pause and play. On the next screen, find Segue FM and turn it on.") {
                        if (a.access) Done("Allowed")
                        else Button({ a.startActivity(Intent(AndroidSettings.ACTION_NOTIFICATION_LISTENER_SETTINGS)) }) { Text("Allow access") }
                    }
                    2 -> Step(Icons.Outlined.QrCodeScanner, "Bring your settings from the PC",
                              "On the PC app: Settings → Accounts → Send to phone. Scan the first code for the Claude key, " +
                              "your hosts and the station; then the Google voices code, if you use those voices.") {
                        if (s.claudeKey.isNotBlank()) Done("Claude key and settings imported")
                        if (s.hasGoogle) Done("Google voices imported")
                        if (s.claudeKey.isBlank() || !s.hasGoogle) Button(a::importFromPc) {
                            Icon(Icons.Outlined.QrCodeScanner, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp))
                            Text(if (s.claudeKey.isBlank()) "Scan a code" else "Scan the Google voices code")
                        }
                        if (s.claudeKey.isBlank()) Text("No PC? Put a Claude API key in Settings → Accounts instead; " +
                                                        "the phone's own voice works without Google.",
                                                        style = MaterialTheme.typography.bodySmall, textAlign = TextAlign.Center,
                                                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    3 -> Step(Icons.Outlined.BatteryAlert, "Keep it running with the screen off",
                              "Samsung and other phones stop apps in the background to save battery. Open Battery and " +
                              "choose Unrestricted, so the host keeps talking with the phone in your pocket.") {
                        FilledTonalButton({
                            a.startActivity(Intent(AndroidSettings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${a.packageName}")))
                        }) { Text("Open app settings") }
                        Text("Spotify's Crossfade and Automix end songs early; the break then comes at the start of " +
                             "the next song. Turn them off in Spotify for breaks at the end of a song.",
                             style = MaterialTheme.typography.bodySmall, textAlign = TextAlign.Center,
                             color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    else -> Step(Icons.Outlined.Mic, "Go on air",
                                 "Play something in Spotify, then tap Go on air. The sign tells you what's happening:") {
                        Light("OFF", Color(0xFF2B2B2B), Color(0xFF7C7C7C), "Not on air")
                        Light("READY", Color(0xFF16843A), Color(0xFFEFFFF3), "On air, waiting for the next break")
                        Light("ON AIR", OnAirRed, Color(0xFFFFF6F0), "The host is talking")
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Outlined.Tune, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                            Spacer(Modifier.width(8.dp))
                            Text("Hosts, jingles and how often the host talks: the Host and Settings tabs.",
                                 style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                }
            }
            Row(Modifier.fillMaxWidth().padding(24.dp), verticalAlignment = Alignment.CenterVertically) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    repeat(pages) { i ->
                        Box(Modifier.size(if (i == pager.currentPage) 10.dp else 8.dp).background(
                            if (i == pager.currentPage) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outlineVariant, CircleShape))
                    }
                }
                Spacer(Modifier.weight(1f))
                val last = pager.currentPage == pages - 1
                Button({ if (last) done() else scope.launch { pager.animateScrollToPage(pager.currentPage + 1) } },
                       Modifier.height(48.dp)) { Text(if (last) "Start" else "Next") }
            }
        }
    }
}

@Composable
private fun Step(icon: ImageVector, title: String, text: String, extra: @Composable ColumnScope.() -> Unit) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 32.dp),
           horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically)) {
        Box(Modifier.size(96.dp).background(MaterialTheme.colorScheme.primaryContainer, CircleShape), contentAlignment = Alignment.Center) {
            Icon(icon, null, Modifier.size(48.dp), tint = MaterialTheme.colorScheme.onPrimaryContainer)
        }
        Text(title, style = MaterialTheme.typography.headlineSmall, textAlign = TextAlign.Center)
        Text(text, style = MaterialTheme.typography.bodyLarge, textAlign = TextAlign.Center, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.height(4.dp))
        extra()
    }
}

@Composable
private fun Done(label: String) = Row(verticalAlignment = Alignment.CenterVertically) {
    Icon(Icons.Outlined.CheckCircle, null, tint = Color(0xFF16843A)); Spacer(Modifier.width(8.dp)); Text(label)
}

@Composable
private fun Light(label: String, bg: Color, fg: Color, meaning: String) = Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
    Box(Modifier.width(110.dp).background(bg, RoundedCornerShape(10.dp)).border(2.dp, fg.copy(alpha = 0.4f), RoundedCornerShape(10.dp))
            .padding(vertical = 6.dp), contentAlignment = Alignment.Center) {
        Text(label, color = fg, fontWeight = FontWeight.Black, letterSpacing = 2.sp)
    }
    Spacer(Modifier.width(12.dp))
    Text(meaning, style = MaterialTheme.typography.bodyMedium)
}
