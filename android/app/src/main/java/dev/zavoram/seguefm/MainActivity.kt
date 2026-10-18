package dev.zavoram.seguefm

import android.Manifest
import android.media.MediaPlayer
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.BarChart
import androidx.compose.material.icons.outlined.Mic
import androidx.compose.material.icons.outlined.Notes
import androidx.compose.material.icons.outlined.Radio
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import java.io.File

/** The app: five tabs like the PC app's (On Air, Host, Settings, Stats, Log), in Material 3. */
class MainActivity : ComponentActivity() {
    lateinit var s: Settings
    private var replay: MediaPlayer? = null
    /** While a past break plays again the sign lights up too, like on the PC. */
    var replayEndsAt = 0L
        private set
    val replayRemainingMs get() = maxOf(0L, replayEndsAt - SystemClock.elapsedRealtime())
    /** Bumped twice a second while the app is open: the live parts of the screens read it. */
    val tick = mutableIntStateOf(0)
    /** Read off the UI thread (Spotify's queue is a big binder call): access and, off air, what plays. */
    @Volatile var access = false
    @Volatile var offAirState: PlayerState? = null
    /** A newer release with a phone app, found when the app opened; "downloading" while it loads. */
    val update = mutableStateOf<Release?>(null)
    val updating = mutableStateOf(false)
    /** The feature tour is showing (after the setup, or from Settings → Help). */
    val touring = mutableStateOf(false)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        s = Settings(this)
        Stats.init(this)
        requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 0)
        if (s.checkUpdates) checkForUpdate()
        setContent {
            SegueTheme {
                LaunchedEffect(Unit) {
                    while (true) {
                        withContext(Dispatchers.IO) {
                            val sp = Spotify(this@MainActivity)
                            access = sp.hasAccess()
                            offAirState = if (access && RadioService.running == null) sp.state() else null
                        }
                        tick.intValue++
                        delay(500)
                    }
                }
                App(this)
            }
        }
    }

    override fun onDestroy() {
        replay?.release()
        super.onDestroy()
    }

    val version: String get() = packageManager.getPackageInfo(packageName, 0).versionName ?: "0"

    fun checkForUpdate(tell: Boolean = false) = Thread {
        val r = runCatching { Updates.check(version) }
        runOnUiThread {
            update.value = r.getOrNull()
            if (tell) toast(r.exceptionOrNull()?.let { "Couldn't reach GitHub: ${it.message}" }
                            ?: r.getOrNull()?.let { "Segue FM ${it.version} is out" } ?: "Segue FM is up to date")
        }
    }.start()

    fun installUpdate() {
        val r = update.value ?: return
        updating.value = true
        Thread {
            val f = runCatching { Updates.download(this, r) }
            runOnUiThread {
                updating.value = false
                f.onSuccess { if (!Updates.install(this, it)) toast("Allow installs from Segue FM, then tap Install again") }
                 .onFailure { toast("Update failed: ${it.message}") }
            }
        }.start()
    }

    /** Redraw now, not at the next tick (after a button press). */
    fun refresh() { tick.intValue++ }

    fun toast(msg: String) = Toast.makeText(this, msg, Toast.LENGTH_LONG).show()

    fun importFromPc() = PcImport.scan(this, { qr ->
        val msg = try { PcImport.apply(qr, s) } catch (e: Exception) { e.message ?: e.toString() }
        toast(msg)
        RadioService.log(msg)
    }, ::toast)

    /** Play a past break again (the last ten are kept). */
    fun replay(f: File) {
        replay?.release()
        replay = null
        if (!f.exists()) return toast("That break's sound was cleaned up; only the last ten are kept")
        replay = MediaPlayer().apply { setDataSource(f.path); prepare(); start() }
        replayEndsAt = SystemClock.elapsedRealtime() + (replay?.duration ?: 0)
    }
}

private enum class Tab(val label: String, val icon: ImageVector) {
    ON_AIR("On Air", Icons.Outlined.Radio), HOST("Host", Icons.Outlined.Mic),
    SETTINGS("Settings", Icons.Outlined.Tune), STATS("Stats", Icons.Outlined.BarChart),
    LOG("Log", Icons.Outlined.Notes),
}

@Composable
private fun App(a: MainActivity) {
    var tab by rememberSaveable { mutableStateOf(Tab.ON_AIR) }
    Settings.rev.intValue
    if (!a.s.tutorialDone) return Tutorial(a) { a.s.tutorialDone = true; tab = Tab.ON_AIR }
    if (a.touring.value) return Tour(a) { a.touring.value = false; a.s.tourOffered = true; tab = Tab.ON_AIR }
    if (!a.s.tourOffered) return TourOffer({ a.touring.value = true }, { a.s.tourOffered = true })
    Scaffold(bottomBar = {
        NavigationBar {
            Tab.entries.forEach { t ->
                NavigationBarItem(selected = tab == t, onClick = { tab = t },
                                  icon = { Icon(t.icon, null) }, label = { Text(t.label) })
            }
        }
    }) { pad ->
        when (tab) {
            Tab.ON_AIR -> OnAirScreen(a, pad)
            Tab.HOST -> HostScreen(a, pad)
            Tab.SETTINGS -> SettingsScreen(a, pad)
            Tab.STATS -> StatsScreen(a, pad)
            Tab.LOG -> LogScreen(a, pad)
        }
    }
}

/** Material You: the phone's wallpaper colours; the station's red where that isn't available. */
@Composable
fun SegueTheme(content: @Composable () -> Unit) {
    val dark = isSystemInDarkTheme()
    val ctx = LocalContext.current
    val scheme = when {
        Build.VERSION.SDK_INT >= 31 -> if (dark) dynamicDarkColorScheme(ctx) else dynamicLightColorScheme(ctx)
        dark -> darkColorScheme(primary = Color(0xFFFFB4A8), primaryContainer = Color(0xFF930A00))
        else -> lightColorScheme(primary = Color(0xFFB71C10), primaryContainer = Color(0xFFFFDAD4))
    }
    MaterialTheme(colorScheme = scheme, content = content)
}

/** The ON AIR sign's red: the same in every theme, like a real studio light. */
val OnAirRed = Color(0xFFD8150C)

/** A scrolling page with a big title, the content in cards below. */
@Composable
fun Page(title: String, pad: PaddingValues, content: @Composable ColumnScope.() -> Unit) {
    Column(
        Modifier.fillMaxSize().padding(pad).verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(title, style = MaterialTheme.typography.headlineLarge, modifier = Modifier.padding(top = 16.dp, bottom = 4.dp))
        content()
    }
}

/** A card with an optional heading, like a PC app preferences group. */
@Composable
fun Section(title: String? = null, sub: String? = null, content: @Composable ColumnScope.() -> Unit) {
    Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow)) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            if (title != null) Column {
                Text(title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
                if (sub != null) Text(sub, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            content()
        }
    }
}

/** A title on the left, a value or control on the right. */
@Composable
fun Line(title: String, sub: String? = null, end: @Composable () -> Unit = {}) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyLarge)
            if (sub != null) Text(sub, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        end()
    }
}
