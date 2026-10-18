package dev.zavoram.seguefm

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings as AndroidSettings
import android.text.InputType
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import android.widget.AdapterView
import android.view.View

/** A plain test screen until the real UI (Material 3) arrives: the key, a few settings, on/off. */
class MainActivity : Activity() {
    private val ui = Handler(Looper.getMainLooper())
    private lateinit var s: Settings
    private lateinit var status: TextView
    private lateinit var logView: TextView
    private lateinit var toggle: Button

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        s = Settings(this)
        requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 0)
        val box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(40, 40, 40, 40) }
        fun label(t: String) = box.addView(TextView(this).apply { text = t; setPadding(0, 24, 0, 0) })
        fun field(t: String, value: String, secret: Boolean = false, save: (String) -> Unit) {
            label(t)
            box.addView(EditText(this).apply {
                setText(value)
                if (secret) inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                setOnFocusChangeListener { _, has -> if (!has) save(text.toString().trim()) }
            })
        }
        fun choice(t: String, options: List<String>, value: String, save: (String) -> Unit) {
            label(t)
            box.addView(Spinner(this).apply {
                adapter = ArrayAdapter(context, android.R.layout.simple_spinner_dropdown_item, options)
                setSelection(options.indexOf(value).coerceAtLeast(0))
                onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
                    override fun onItemSelected(a: AdapterView<*>?, v: View?, i: Int, id: Long) = save(options[i])
                    override fun onNothingSelected(a: AdapterView<*>?) {}
                }
            })
        }

        box.addView(TextView(this).apply { text = "Segue FM"; textSize = 26f })
        status = TextView(this).apply { textSize = 16f; setPadding(0, 16, 0, 16) }
        box.addView(status)
        toggle = Button(this).apply { setOnClickListener { onToggle() } }
        box.addView(toggle)
        box.addView(Button(this).apply {
            text = "Import from PC (QR code)"
            setOnClickListener { importFromPc() }
        })
        box.addView(Button(this).apply {
            text = "Allow notification access"
            setOnClickListener { startActivity(Intent(AndroidSettings.ACTION_NOTIFICATION_LISTENER_SETTINGS)) }
        })
        field("Claude API key", s.claudeKey, secret = true) { s.claudeKey = it }
        field("Workspace ID (only if the key needs one)", s.workspaceId) { s.workspaceId = it }
        choice("Script writer", listOf("claude-sonnet-5", "claude-haiku-4-5", "claude-opus-5"), s.model) { s.model = it }
        choice("Language", listOf("en", "cs"), s.language) { s.language = it }
        choice("Transition", listOf("pause", "duck"), s.transition) { s.transition = it }
        field("Break every N songs", s.everyN.toString()) { v -> v.toIntOrNull()?.let { s.everyN = it.coerceIn(1, 20) } }
        field("Host name", s.hostName) { s.hostName = it }
        field("Personality", s.personality) { s.personality = it.ifBlank { Settings.DEFAULT_PERSONALITY } }
        field("Station name", s.stationName) { s.stationName = it }
        logView = TextView(this).apply { textSize = 12f; setPadding(0, 30, 0, 0); setTextIsSelectable(true) }
        box.addView(logView)
        setContentView(ScrollView(this).apply { addView(box) })

        RadioService.onLog = { ui.post { showLog() } }
        ui.post(object : Runnable {
            override fun run() { refresh(); ui.postDelayed(this, 1000) }
        })
    }

    override fun onDestroy() {
        RadioService.onLog = null
        super.onDestroy()
    }

    private fun onToggle() {
        currentFocus?.clearFocus()   // saves the field being edited
        if (RadioService.running != null) RadioService.stop(this) else RadioService.start(this)
        ui.postDelayed({ refresh() }, 300)
    }

    private fun importFromPc() {
        PcImport.scan(this, { qr ->
            Thread {
                val msg = try { PcImport.apply(qr, s) } catch (e: Exception) { e.message ?: e.toString() }
                ui.post {
                    android.widget.Toast.makeText(this, msg, android.widget.Toast.LENGTH_LONG).show()
                    RadioService.log(msg)
                    recreate()   // show the imported values
                }
            }.start()
        }, { msg -> android.widget.Toast.makeText(this, msg, android.widget.Toast.LENGTH_SHORT).show() })
    }

    private fun refresh() {
        val st = RadioService.running
        toggle.text = if (st == null) "Go on air" else "Go off air"
        toggle.isEnabled = s.claudeKey.isNotBlank() && Spotify(this).hasAccess()
        val ps = st?.lastState ?: Spotify(this).state()
        status.text = buildString {
            if (!Spotify(this@MainActivity).hasAccess()) append("Needs notification access (button below).\n")
            if (s.claudeKey.isBlank()) append("Needs a Claude API key.\n")
            if (ps == null) append("Spotify isn't playing.")
            else append("${if (ps.playing) "▶" else "⏸"} ${ps.track}\n${fmt(ps.positionMs)} / ${fmt(ps.durationMs)}" +
                        "\nNext: ${ps.next ?: "?"}")
            if (st != null) {
                append("\n\n")
                append(st.talking?.let { "🔴 ON AIR: introducing $it" }
                    ?: "${st.counter} / ${s.everyN} songs toward the next break")
            }
        }
        showLog()
    }

    private fun showLog() {
        logView.text = synchronized(RadioService.logLines) { RadioService.logLines.take(80).joinToString("\n") }
    }
}
