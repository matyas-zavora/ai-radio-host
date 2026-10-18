package dev.zavoram.seguefm

import android.content.Intent
import android.provider.Settings as AndroidSettings
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Campaign
import androidx.compose.material.icons.outlined.PlayArrow
import androidx.compose.material.icons.outlined.QrCodeScanner
import androidx.compose.material.icons.outlined.NotificationsActive
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.material3.OutlinedButton
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.draw.shadow
import androidx.compose.foundation.border
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

@Composable
fun OnAirScreen(a: MainActivity, pad: PaddingValues) {
    a.tick.intValue; Settings.rev.intValue   // redraw twice a second and on every settings change
    val s = a.s
    val st = RadioService.running
    val access = a.access
    val ps = st?.lastState ?: a.offAirState
    Page(s.stationName.ifBlank { "Segue FM" }, pad) {
        if (!access || s.claudeKey.isBlank()) Section("Before the first break") {
            if (!access) Line("Let Segue FM see what Spotify plays", "Notification access, nothing else") {
                FilledTonalButton({ a.startActivity(Intent(AndroidSettings.ACTION_NOTIFICATION_LISTENER_SETTINGS)) }) {
                    Icon(Icons.Outlined.NotificationsActive, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)); Text("Allow")
                }
            }
            if (s.claudeKey.isBlank()) Line("Bring your settings over", "On the PC: Settings → Accounts → Send to phone") {
                FilledTonalButton(a::importFromPc) {
                    Icon(Icons.Outlined.QrCodeScanner, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp)); Text("Scan")
                }
            }
        }
        a.update.value?.let { r ->
            Section("Segue FM ${r.version} is out", "You have ${a.version}") {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(a::installUpdate, enabled = !a.updating.value) { Text(if (a.updating.value) "Downloading…" else "Install") }
                    OutlinedButton({ a.startActivity(Intent(Intent.ACTION_VIEW, android.net.Uri.parse(r.page))) }) { Text("What's new") }
                }
            }
        }
        OnAirSign(a, st)
        Section("Now playing") {
            if (ps == null) Text(if (access) "Start some music in Spotify" else "—",
                                 color = MaterialTheme.colorScheme.onSurfaceVariant)
            else {
                Text(ps.track.title, style = MaterialTheme.typography.titleLarge, maxLines = 2, overflow = TextOverflow.Ellipsis)
                Text(ps.track.artists.joinToString(), color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1,
                     overflow = TextOverflow.Ellipsis)
                LinearProgressIndicator(
                    progress = { if (ps.durationMs > 0) ps.positionMs.toFloat() / ps.durationMs else 0f },
                    modifier = Modifier.fillMaxWidth(), drawStopIndicator = {})
                Row { Text(fmt(ps.positionMs), style = MaterialTheme.typography.labelMedium); Spacer(Modifier.weight(1f))
                      Text(fmt(ps.durationMs), style = MaterialTheme.typography.labelMedium) }
                Line("Up next", ps.next?.toString() ?: "Spotify's queue is empty")
            }
        }
        val history = st?.let { synchronized(it.history) { it.history.toList() } }.orEmpty()
        if (history.isNotEmpty()) Section("Breaks", "Every break since going on air, newest first") {
            history.forEach { b -> BreakCard(a, b) }
        }
    }
}

/** The studio light, as on the PC: grey OFF, green READY (on air, waiting), red pulsing ON AIR
 *  (the host talking, or a past break playing again), with a timer under it. */
private enum class Light(val label: String, val bg: Color, val fg: Color, val border: Color, val glow: Color) {
    OFF("OFF", Color(0xFF2B2B2B), Color(0xFF7C7C7C), Color(0xFF3D3D3D), Color.Transparent),
    READY("READY", Color(0xFF16843A), Color(0xFFEFFFF3), Color(0xFF3FD36B), Color(0xFF2BD45F)),
    LIVE("ON AIR", OnAirRed, Color(0xFFFFF6F0), Color(0xFFFF5A40), Color(0xFFFF2A14)),
}

@Composable
private fun OnAirSign(a: MainActivity, st: Station?) {
    a.tick.intValue; Settings.rev.intValue   // its own reads: Compose skips it when only the parent redraws
    val s = a.s
    val replaying = a.replayRemainingMs > 0
    val light = when { st?.talking != null || replaying -> Light.LIVE; st != null -> Light.READY; else -> Light.OFF }
    val pulse by rememberInfiniteTransition(label = "pulse").animateFloat(
        0.45f, 1f, infiniteRepeatable(tween(800), RepeatMode.Reverse), label = "pulse")
    val bg by animateColorAsState(light.bg, tween(250), label = "bg")
    val border by animateColorAsState(light.border, tween(250), label = "border")
    val glow = when (light) { Light.LIVE -> light.glow.copy(alpha = pulse); Light.READY -> light.glow.copy(alpha = 0.5f); else -> Color.Transparent }
    val timer = when { st?.talking != null -> st.timer(); replaying -> fmt(a.replayRemainingMs); else -> st?.timer().orEmpty() }
    Column(Modifier.fillMaxWidth().padding(top = 8.dp), horizontalAlignment = Alignment.CenterHorizontally,
           verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Column(
            Modifier.fillMaxWidth(0.82f)
                .shadow(if (light == Light.OFF) 0.dp else if (light == Light.LIVE) (10 + 14 * pulse).dp else 12.dp,
                        RoundedCornerShape(18.dp), ambientColor = glow, spotColor = glow)
                .background(bg, RoundedCornerShape(18.dp))
                .border(3.dp, border, RoundedCornerShape(18.dp))
                .padding(vertical = 14.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Text(light.label, color = light.fg, fontSize = 38.sp, fontWeight = FontWeight.Black, letterSpacing = 8.sp)
            Text(timer.ifEmpty { "\u00a0" }, color = light.fg, fontSize = 20.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = 3.sp)
        }
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text(s.host.name.ifEmpty { "Unnamed host" } + " on the mic", style = MaterialTheme.typography.titleMedium)
            Text(when {
                     st != null -> st.status()
                     replaying -> "Playing a past break"
                     else -> "${s.everyN.songs()} between breaks · ${transitionName(s.transition)}"
                 }, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                 textAlign = TextAlign.Center)
            st?.handoverTo?.let { Text("${it.ifEmpty { "Unnamed host" }} takes over after the next break",
                                        style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.primary) }
        }
        if (st != null) Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            val canRequest = st.talking == null && !st.breakDue && !st.forceBreak
            FilledTonalButton({ st.requestBreak(); a.refresh() }, Modifier.weight(1f).height(52.dp), enabled = canRequest) {
                Icon(Icons.Outlined.Campaign, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp))
                Text(when { canRequest -> "Break after this song"; st.forceBreak -> "Break requested"; else -> "Break coming up" })
            }
            OutlinedButton({ RadioService.stop(a); a.refresh() }, Modifier.height(52.dp)) { Text("Go off air") }
        } else Button({ RadioService.start(a); a.refresh() }, Modifier.fillMaxWidth().height(56.dp),
                      enabled = s.claudeKey.isNotBlank() && a.access,
                      colors = ButtonDefaults.buttonColors(containerColor = OnAirRed, contentColor = Color.White)) {
            Text("Go on air", style = MaterialTheme.typography.titleMedium)
        }
    }
}

@Composable
private fun BreakCard(a: MainActivity, b: Break) {
    Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
        Row(Modifier.padding(start = 16.dp, top = 8.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(listOfNotNull(b.time, b.host.ifEmpty { null }, b.kind.ifEmpty { null }).joinToString(" · "),
                 style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary, modifier = Modifier.weight(1f))
            IconButton({ a.replay(b.audio) }) { Icon(Icons.Outlined.PlayArrow, "Play again") }
        }
        Text(b.next.toString(), style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(horizontal = 16.dp))
        Text(b.script, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
             modifier = Modifier.padding(start = 16.dp, end = 16.dp, top = 4.dp, bottom = 16.dp))
    }
}

fun Int.songs() = "$this song${if (this != 1) "s" else ""}"

fun transitionName(t: String) = when (t) { "duck" -> "talks over the music"; "jingle" -> "jingles"; else -> "pauses the music" }
