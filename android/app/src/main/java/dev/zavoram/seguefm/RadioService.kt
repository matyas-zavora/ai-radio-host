package dev.zavoram.seguefm

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.IBinder
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Keeps the radio running with the screen off: Android doesn't stop a foreground service. */
class RadioService : Service() {
    private var station: Station? = null
    private var thread: Thread? = null
    private val updates = android.os.Handler(android.os.Looper.getMainLooper())

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }
        if (station == null) {
            startForeground(1, notification("Waiting for Spotify"),
                            ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
            Stats.init(this)
            val st = Station(this, Settings(this), ::log)
            station = st
            running = st
            thread = Thread({ st.run() }, "segue-loop").apply { start() }
            updates.post(object : Runnable {   // the notification says who's on and what's next
                override fun run() {
                    if (station !== st) return
                    getSystemService(NotificationManager::class.java)
                        .notify(1, notification(listOf(st.timer(), st.status()).filter { it.isNotEmpty() }.joinToString(" · "), Settings(this@RadioService).host.name))
                    updates.postDelayed(this, 5000)
                }
            })
        }
        return START_STICKY
    }

    override fun onDestroy() {
        station?.stopped = true
        running = null
        station = null
        log("Stopping…")
        super.onDestroy()
    }

    private fun notification(text: String, host: String = ""): Notification {
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "On air", NotificationManager.IMPORTANCE_LOW))
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java),
                                             PendingIntent.FLAG_IMMUTABLE)
        val stop = PendingIntent.getService(this, 1, Intent(this, RadioService::class.java).setAction(ACTION_STOP),
                                            PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(if (host.isEmpty()) "Segue FM is on air" else "Segue FM · $host on the mic")
            .setContentText(text)
            .setContentIntent(open)
            .addAction(Notification.Action.Builder(null, "Go off air", stop).build())
            .setOngoing(true)
            .build()
    }

    companion object {
        private const val CHANNEL = "on_air"
        private const val ACTION_STOP = "stop"
        @Volatile var running: Station? = null
            private set
        val logLines = ArrayDeque<String>()
        var onLog: ((String) -> Unit)? = null

        fun log(line: String) {
            val l = SimpleDateFormat("HH:mm:ss", Locale.ROOT).format(Date()) + "  " + line
            android.util.Log.i("Segue", line)
            synchronized(logLines) {
                logLines.addFirst(l)
                while (logLines.size > 300) logLines.removeLast()
            }
            onLog?.invoke(l)
        }

        fun start(ctx: Context) = ctx.startForegroundService(Intent(ctx, RadioService::class.java))
        fun stop(ctx: Context) = ctx.stopService(Intent(ctx, RadioService::class.java))
    }
}
