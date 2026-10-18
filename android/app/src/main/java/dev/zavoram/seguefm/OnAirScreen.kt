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

@Composable
private fun OnAirSign(a: MainActivity, st: Station?) {
    a.tick.intValue; Settings.rev.intValue   // its own reads: Compose skips it when only the parent redraws
    val s = a.s
    val on = st != null
    val talking = st?.talking != null
    val pulse by rememberInfiniteTransition(label = "pulse").animateFloat(
        1f, 0.55f, infiniteRepeatable(tween(900), RepeatMode.Reverse), label = "pulse")
    val bg by animateColorAsState(if (on) OnAirRed else MaterialTheme.colorScheme.surfaceContainerHighest, label = "bg")
    val fg = if (on) Color.White else MaterialTheme.colorScheme.onSurface
    Card(Modifier.fillMaxWidth(), shape = RoundedCornerShape(28.dp), colors = CardDefaults.cardColors(containerColor = bg)) {
        Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(12.dp).alpha(if (talking) pulse else 1f).background(if (on) Color.White else MaterialTheme.colorScheme.outline, CircleShape))
                Spacer(Modifier.width(10.dp))
                Text(if (on) "ON AIR" else "OFF AIR", color = fg, fontSize = 30.sp, fontWeight = FontWeight.Black, letterSpacing = 3.sp)
                Spacer(Modifier.weight(1f))
                if (talking) Text(fmt(st.talkRemainingMs), color = fg, style = MaterialTheme.typography.titleLarge)
            }
            Column {
                Text(s.host.name.ifEmpty { "Unnamed host" } + " on the mic", color = fg, style = MaterialTheme.typography.titleMedium)
                Text(if (st == null) "${s.everyN.songs()} between breaks · ${transitionName(s.transition)}"
                     else st.status(), color = fg.copy(alpha = 0.8f), style = MaterialTheme.typography.bodyMedium)
                st?.handoverTo?.let { Text("${it.ifEmpty { "Unnamed host" }} takes over after the next break",
                                            color = fg.copy(alpha = 0.8f), style = MaterialTheme.typography.bodyMedium) }
            }
            if (on) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                val canRequest = !talking && !st.breakDue && !st.forceBreak
                Button({ st.requestBreak(); a.refresh() }, enabled = canRequest,
                       colors = ButtonDefaults.buttonColors(containerColor = Color.White, contentColor = OnAirRed,
                           disabledContainerColor = Color.White.copy(alpha = 0.25f), disabledContentColor = Color.White.copy(alpha = 0.7f))) {
                    Icon(Icons.Outlined.Campaign, null, Modifier.size(18.dp)); Spacer(Modifier.width(8.dp))
                    Text(when { canRequest -> "Break after this song"; st.forceBreak -> "Break requested"; else -> "Break coming up" })
                }
                Spacer(Modifier.weight(1f))
                Button({ RadioService.stop(a); a.refresh() }, colors = ButtonDefaults.buttonColors(containerColor = Color.Black.copy(alpha = 0.25f), contentColor = Color.White)) {
                    Text("Go off air")
                }
            } else Button({ RadioService.start(a); a.refresh() }, Modifier.fillMaxWidth().height(52.dp),
                          enabled = a.s.claudeKey.isNotBlank() && a.access,
                          colors = ButtonDefaults.buttonColors(containerColor = OnAirRed, contentColor = Color.White)) {
                Text("Go on air", style = MaterialTheme.typography.titleMedium)
            }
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
