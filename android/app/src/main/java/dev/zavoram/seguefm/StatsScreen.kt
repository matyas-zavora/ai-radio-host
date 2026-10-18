package dev.zavoram.seguefm

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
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
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.geometry.RoundRect
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import java.time.format.DateTimeFormatter
import java.util.Locale

@Composable
fun StatsScreen(a: MainActivity, pad: PaddingValues) {
    var resets by remember { mutableIntStateOf(0) }
    var confirm by remember { mutableStateOf(false) }
    val s = remember(resets, RadioService.running?.history?.size) { Stats.summary() }
    val google = a.getSharedPreferences("google_usage", 0).getInt(java.time.LocalDate.now().toString().take(7), 0)
    Page("Stats", pad) {
        Text("Stored only on this phone and never sent anywhere. Counts and costs only, no song names.",
             style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        val tiles = listOf("${s.today}" to "breaks today", "${s.week}" to "this week", "${s.all}" to "all time",
                           "$%.2f".format(s.costMonth) to "AI this month", "%.1f h".format(s.air / 3600) to "on air",
                           "${google / 1000}k" to "Google voice characters this month")
        tiles.chunked(2).forEach { row ->
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                row.forEach { (v, caption) ->
                    Card(Modifier.weight(1f), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer)) {
                        Column(Modifier.padding(16.dp)) {
                            Text(v, style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.SemiBold)
                            Text(caption, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
        }
        Section("Breaks per day", "The last ${Stats.DAYS} days · tap a day") { Chart(s) }
        Section("Hosts") {
            if (s.hosts.isEmpty()) Line("No breaks yet", "Go on air and they show up here")
            s.hosts.entries.sortedByDescending { it.value.breaks }.forEach { (name, h) ->
                val extra = listOf("farewell" to h.farewell, "arrival" to h.arrival).filter { it.second > 0 }
                    .joinToString("") { " · ${it.second} ${it.first}${if (it.second != 1) "s" else ""}" }
                Line(name.ifEmpty { "Unnamed host" }, "${h.breaks} break${if (h.breaks != 1) "s" else ""} · " +
                     "%.1f h on the mic".format(h.air / 3600) + extra)
            }
        }
        Section("Reliability") {
            Line("Breaks that played", s.playedShare?.let { "%.0f %% of %d".format(it * 100, s.all + s.skipped) } ?: "—")
            s.reasons.entries.sortedByDescending { it.value }.forEach { (r, n) -> Line("Skipped: $r", "$n×") }
        }
        Section("Cost", "Estimated from the script writer's published prices") {
            listOf("Per break, on average" to "$%.4f".format(s.costPerBreak),
                   "This month, at this pace" to "$%.2f".format(s.monthEstimate),
                   "All time" to "$%.2f".format(s.cost),
                   "Most spent on" to (s.models.maxByOrNull { it.value }?.key ?: "—"),
                   "Tokens (in / out)" to "%,d / %,d".format(s.tokensIn, s.tokensOut)).forEach { (t, v) -> Line(t, v) }
        }
        OutlinedButton({ confirm = true }, Modifier.align(Alignment.CenterHorizontally)) { Text("Reset statistics") }
    }
    if (confirm) AlertDialog({ confirm = false }, title = { Text("Reset statistics?") },
        text = { Text("All counts and costs on this phone are deleted.") },
        confirmButton = { TextButton({ Stats.reset(); resets++; confirm = false }) { Text("Reset") } },
        dismissButton = { TextButton({ confirm = false }) { Text("Cancel") } })
}

/** Stacked bars: played under skipped, 2dp gaps, rounded only at the bar's end; tap a day for its numbers. */
@Composable
private fun Chart(s: Stats.Summary) {
    val days = s.days.entries.toList()
    val top = maxOf(1, days.maxOf { it.value[0] + it.value[1] })
    val played = MaterialTheme.colorScheme.primary
    val skipped = MaterialTheme.colorScheme.tertiary
    val grid = MaterialTheme.colorScheme.outlineVariant
    var picked by remember { mutableIntStateOf(days.size - 1) }
    val fmt = DateTimeFormatter.ofPattern("EEE d MMM", Locale.ENGLISH)
    val (d, n) = days[picked]
    Text("${if (picked == days.size - 1) "Today" else d.format(fmt)}: ${n[0]} played, ${n[1]} skipped",
         style = MaterialTheme.typography.bodyMedium)
    Canvas(Modifier.fillMaxWidth().height(140.dp).pointerInput(days.size) {
        detectTapGestures { picked = (it.x / size.width * days.size).toInt().coerceIn(0, days.size - 1) }
    }) {
        val slot = size.width / days.size
        val gap = 2.dp.toPx()
        drawLine(grid, Offset(0f, size.height), Offset(size.width, size.height), 1.dp.toPx())
        days.forEachIndexed { i, (_, v) ->
            var y = size.height
            val x = i * slot + gap / 2
            val w = maxOf(2f, slot - gap)
            listOf(v[0] to played, v[1] to skipped).forEachIndexed { j, (count, color) ->
                if (count == 0) return@forEachIndexed
                val h = count.toFloat() / top * (size.height - 4.dp.toPx())
                y -= h
                val end = j == 1 || v[1] == 0
                val r = if (end) minOf(4.dp.toPx(), w / 2, h) else 0f
                val c = if (i == picked || picked == days.size - 1) color else color.copy(alpha = 0.55f)
                drawPath(Path().apply {
                    addRoundRect(RoundRect(x, y, x + w, y + h, CornerRadius(r), CornerRadius(r), CornerRadius.Zero, CornerRadius.Zero))
                }, c)
                y -= gap
            }
        }
    }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Legend(played, "Played"); Spacer(Modifier.width(16.dp)); Legend(skipped, "Skipped")
        Spacer(Modifier.weight(1f))
        Text("max $top a day", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun Legend(c: Color, label: String) = Row(verticalAlignment = Alignment.CenterVertically) {
    Box(Modifier.size(10.dp).background(c, CircleShape)); Spacer(Modifier.width(6.dp))
    Text(label, style = MaterialTheme.typography.labelMedium)
}

@Composable
fun LogScreen(a: MainActivity, pad: PaddingValues) {
    a.tick.intValue
    val lines = synchronized(RadioService.logLines) { RadioService.logLines.take(200) }
    Page("Log", pad) {
        if (lines.isEmpty()) Text("Nothing yet: go on air and the station's steps show up here.",
                                  color = MaterialTheme.colorScheme.onSurfaceVariant)
        SelectionContainer {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                lines.forEach { Text(it, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall) }
            }
        }
    }
}
