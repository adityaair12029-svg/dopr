package run.freefall.android

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.RectF
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.text.InputType
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.content.ContextCompat

class FreefallOverlayService : Service(), StandaloneAgentCoordinator.Listener {

    companion object {
        @Volatile
        var instance: FreefallOverlayService? = null
    }

    private lateinit var wm: WindowManager
    private lateinit var store: FreefallConfigStore
    private lateinit var hudParams: WindowManager.LayoutParams
    private val mainHandler = Handler(Looper.getMainLooper())

    private var hudView: LinearLayout? = null
    private var annotationView: TargetRingView? = null
    private var statusLabel: TextView? = null
    private var dotView: View? = null
    private var commandRow: LinearLayout? = null
    private var commandInput: EditText? = null
    private var approvalRow: LinearLayout? = null
    private var approvalText: TextView? = null
    private var micButton: Button? = null
    private var collapseBtn: Button? = null

    private var recognizer: SpeechRecognizer? = null
    private var listening = false
    private var expanded = true

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        instance = this
        store = FreefallConfigStore(this)
        wm = getSystemService(WINDOW_SERVICE) as WindowManager
        StandaloneAgentCoordinator.initTts(this)
        startOverlayForeground()
        attachAnnotationLayer()
        attachHud()
        StandaloneAgentCoordinator.addListener(this)
        if (store.alwaysOnMic) {
            scheduleRestartListening(400L)
        }
    }

    override fun onDestroy() {
        if (instance === this) instance = null
        StandaloneAgentCoordinator.removeListener(this)
        mainHandler.removeCallbacksAndMessages(null)
        recognizer?.destroy()
        recognizer = null
        hudView?.let { runCatching { wm.removeView(it) } }
        annotationView?.let { runCatching { wm.removeView(it) } }
        super.onDestroy()
    }

    private fun startOverlayForeground() {
        val channelId = "freefall_hud"
        val mgr = getSystemService(NotificationManager::class.java)
        mgr.createNotificationChannel(
            NotificationChannel(channelId, "Freefall Floating HUD", NotificationManager.IMPORTANCE_LOW)
        )
        val note = Notification.Builder(this, channelId)
            .setContentTitle("Freefall HUD Active")
            .setContentText("Floating assistant controls ready")
            .setSmallIcon(android.R.drawable.ic_menu_compass)
            .build()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(1002, note, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(1002, note)
        }
    }

    private fun overlayWindowType(): Int =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
        else @Suppress("DEPRECATION") WindowManager.LayoutParams.TYPE_PHONE

    private fun attachAnnotationLayer() {
        val view = TargetRingView(this)
        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            overlayWindowType(),
            WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        )
        runCatching {
            wm.addView(view, lp)
            annotationView = view
        }
    }

    private fun attachHud() {
        hudParams = WindowManager.LayoutParams(
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            overlayWindowType(),
            WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP or Gravity.START
            x = 28
            y = 140
        }

        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = FreefallTheme.cardDrawable(FreefallTheme.surfaceSunken, FreefallTheme.hairlineStrong, 28f)
            setPadding(22, 16, 22, 16)
        }

        // Draggable header bar
        val header = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }

        val dot = View(this).apply {
            background = FreefallTheme.pillDrawable(FreefallTheme.landed, Color.TRANSPARENT, 12f)
        }
        dotView = dot
        header.addView(dot, LinearLayout.LayoutParams(16, 16).apply { marginEnd = 12 })

        val label = TextView(this).apply {
            text = "Freefall · Ready"
            setTextColor(FreefallTheme.ink)
            textSize = 13f
            setPadding(0, 0, 14, 0)
        }
        statusLabel = label
        header.addView(label, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT))

        val collapse = makeMiniBtn("—", FreefallTheme.surfaceRaised, FreefallTheme.ink2).apply {
            setOnClickListener {
                expanded = !expanded
                text = if (expanded) "—" else "+"
                commandRow?.visibility = if (expanded) View.VISIBLE else View.GONE
            }
        }
        collapseBtn = collapse
        header.addView(collapse, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { marginEnd = 8 })

        val stopBtn = makeMiniBtn("Stop", FreefallTheme.cutaway, Color.WHITE).apply {
            setOnClickListener {
                StandaloneAgentCoordinator.stopTask()
                stopSelf()
            }
        }
        header.addView(stopBtn)

        var startX = 0
        var startY = 0
        var touchX = 0f
        var touchY = 0f
        header.setOnTouchListener { _, ev ->
            when (ev.action) {
                MotionEvent.ACTION_DOWN -> {
                    startX = hudParams.x
                    startY = hudParams.y
                    touchX = ev.rawX
                    touchY = ev.rawY
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    hudParams.x = startX + (ev.rawX - touchX).toInt()
                    hudParams.y = startY + (ev.rawY - touchY).toInt()
                    runCatching { wm.updateViewLayout(card, hudParams) }
                    true
                }
                else -> false
            }
        }
        card.addView(header)

        // Command bar
        val cmdRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 12, 0, 0)
        }
        val input = EditText(this).apply {
            hint = "Ask Freefall..."
            setTextColor(FreefallTheme.ink)
            setHintTextColor(FreefallTheme.ink3)
            textSize = 13f
            maxLines = 1
            isSingleLine = true
            inputType = InputType.TYPE_CLASS_TEXT
            setPadding(16, 10, 16, 10)
            background = FreefallTheme.pillDrawable(FreefallTheme.surface, FreefallTheme.hairline, 16f)
        }
        commandInput = input
        cmdRow.addView(input, LinearLayout.LayoutParams(340, LinearLayout.LayoutParams.WRAP_CONTENT).apply { marginEnd = 8 })

        val micBtn = makeMiniBtn("Mic", FreefallTheme.surfaceRaised, FreefallTheme.ink).apply {
            setOnClickListener {
                if (listening) stopListening() else startListeningOnce()
            }
        }
        micButton = micBtn
        cmdRow.addView(micBtn, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { marginEnd = 8 })

        val goBtn = makeMiniBtn("Run", FreefallTheme.canopy, Color.BLACK).apply {
            setOnClickListener {
                val goal = input.text.toString().trim()
                if (goal.isNotEmpty()) {
                    StandaloneAgentCoordinator.startTask(applicationContext, goal)
                }
            }
        }
        cmdRow.addView(goBtn)
        commandRow = cmdRow
        card.addView(cmdRow)

        // Approval row
        val appRow = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
            setPadding(0, 12, 0, 0)
        }
        val appLabel = TextView(this).apply {
            setTextColor(FreefallTheme.hold)
            textSize = 12f
            setPadding(0, 0, 0, 8)
        }
        approvalText = appLabel
        val btnPair = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        btnPair.addView(
            makeMiniBtn("Approve", FreefallTheme.landed, Color.BLACK).apply {
                setOnClickListener { StandaloneAgentCoordinator.approvePending(true) }
            },
            LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = 8 }
        )
        btnPair.addView(
            makeMiniBtn("Skip", FreefallTheme.cutaway, Color.WHITE).apply {
                setOnClickListener { StandaloneAgentCoordinator.approvePending(false) }
            },
            LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        )
        appRow.addView(appLabel)
        appRow.addView(btnPair)
        approvalRow = appRow
        card.addView(appRow)

        wm.addView(card, hudParams)
        hudView = card
    }

    private fun makeMiniBtn(label: String, bg: Int, fg: Int): Button = Button(this).apply {
        text = label
        setTextColor(fg)
        textSize = 11.5f
        isAllCaps = false
        isSingleLine = true
        minWidth = 0
        minimumWidth = 0
        minHeight = 0
        minimumHeight = 0
        setPadding(22, 10, 22, 10)
        background = FreefallTheme.pillDrawable(bg, Color.TRANSPARENT, 16f)
    }

    override fun onStateChanged(phase: AgentPhase, status: String, pendingSummary: String?) {
        val dotColor = when (phase) {
            AgentPhase.IDLE -> FreefallTheme.landed
            AgentPhase.WAITING_APPROVAL -> FreefallTheme.hold
            AgentPhase.ERROR -> FreefallTheme.cutaway
            AgentPhase.LISTENING -> FreefallTheme.sky
            else -> FreefallTheme.canopy
        }
        dotView?.background = FreefallTheme.pillDrawable(dotColor, Color.TRANSPARENT, 12f)
        statusLabel?.text = "Freefall · ${phase.label}"
        if (pendingSummary != null) {
            approvalText?.text = "Next: $pendingSummary"
            approvalRow?.visibility = View.VISIBLE
        } else {
            approvalRow?.visibility = View.GONE
        }
    }

    override fun onLogAppended(line: String) = Unit

    override fun onTargetHighlight(x: Float?, y: Float?, label: String?) {
        annotationView?.setTarget(x, y, label)
    }

    private fun hasMicPermission(): Boolean =
        ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    private fun scheduleRestartListening(delayMs: Long) {
        mainHandler.postDelayed({
            if (instance != null && store.alwaysOnMic) {
                if (StandaloneAgentCoordinator.isSpeaking) {
                    scheduleRestartListening(450L)
                } else if (!listening) {
                    startListeningOnce()
                }
            }
        }, delayMs)
    }

    private fun startListeningOnce() {
        if (!hasMicPermission() || !SpeechRecognizer.isRecognitionAvailable(this)) return
        if (recognizer == null) {
            recognizer = SpeechRecognizer.createSpeechRecognizer(this).apply {
                setRecognitionListener(object : RecognitionListener {
                    override fun onReadyForSpeech(params: Bundle?) {
                        listening = true
                        micButton?.background = FreefallTheme.pillDrawable(FreefallTheme.sky, Color.TRANSPARENT, 16f)
                    }

                    override fun onBeginningOfSpeech() = Unit
                    override fun onRmsChanged(rmsdB: Float) = Unit
                    override fun onBufferReceived(buffer: ByteArray?) = Unit
                    override fun onEndOfSpeech() {
                        listening = false
                        micButton?.background = FreefallTheme.pillDrawable(FreefallTheme.surfaceRaised, Color.TRANSPARENT, 16f)
                    }

                    override fun onError(error: Int) {
                        listening = false
                        micButton?.background = FreefallTheme.pillDrawable(FreefallTheme.surfaceRaised, Color.TRANSPARENT, 16f)
                        if (store.alwaysOnMic) scheduleRestartListening(650L)
                    }

                    override fun onResults(results: Bundle?) {
                        listening = false
                        micButton?.background = FreefallTheme.pillDrawable(FreefallTheme.surfaceRaised, Color.TRANSPARENT, 16f)
                        val spoken = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()?.trim().orEmpty()
                        if (spoken.isNotEmpty()) {
                            handleSpokenInput(spoken)
                        }
                        if (store.alwaysOnMic) scheduleRestartListening(500L)
                    }

                    override fun onPartialResults(partialResults: Bundle?) = Unit
                    override fun onEvent(eventType: Int, params: Bundle?) = Unit
                })
            }
        }
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false)
        }
        runCatching { recognizer?.startListening(intent) }
    }

    private fun stopListening() {
        listening = false
        runCatching { recognizer?.stopListening() }
        micButton?.background = FreefallTheme.pillDrawable(FreefallTheme.surfaceRaised, Color.TRANSPARENT, 16f)
    }

    private fun handleSpokenInput(spoken: String) {
        val lower = spoken.lowercase()
        if (StandaloneAgentCoordinator.pendingSummary != null) {
            when {
                lower in setOf("approve", "yes", "allow", "ok", "okay", "go") -> {
                    StandaloneAgentCoordinator.approvePending(true)
                    return
                }
                lower in setOf("skip", "no", "deny", "stop", "cancel") -> {
                    StandaloneAgentCoordinator.approvePending(false)
                    return
                }
            }
        }
        if (lower == "stop freefall" || lower == "stop agent") {
            StandaloneAgentCoordinator.stopTask()
            return
        }
        commandInput?.setText(spoken)
        StandaloneAgentCoordinator.startTask(applicationContext, spoken)
    }

    private class TargetRingView(context: Context) : View(context) {
        private var targetX: Float? = null
        private var targetY: Float? = null
        private var targetLabel: String? = null

        private val ringPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = 7f
            color = FreefallTheme.canopy
        }
        private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.FILL
            color = FreefallTheme.canopySoft
        }
        private val pillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.FILL
            color = FreefallTheme.surfaceSunken
        }
        private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = FreefallTheme.ink
            textSize = 32f
        }

        fun setTarget(x: Float?, y: Float?, label: String?) {
            targetX = x
            targetY = y
            targetLabel = label
            invalidate()
        }

        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            val x = targetX ?: return
            val y = targetY ?: return
            canvas.drawCircle(x, y, 42f, fillPaint)
            canvas.drawCircle(x, y, 42f, ringPaint)
            val lbl = targetLabel?.take(28) ?: return
            val w = textPaint.measureText(lbl)
            val boxLeft = (x - w / 2f - 18f).coerceIn(12f, (width - w - 48f).coerceAtLeast(12f))
            val boxTop = (y - 98f).coerceAtLeast(24f)
            val rect = RectF(boxLeft, boxTop, boxLeft + w + 36f, boxTop + 52f)
            canvas.drawRoundRect(rect, 16f, 16f, pillPaint)
            canvas.drawRoundRect(rect, 16f, 16f, ringPaint.apply { strokeWidth = 3f })
            ringPaint.strokeWidth = 7f
            canvas.drawText(lbl, boxLeft + 18f, boxTop + 36f, textPaint)
        }
    }
}
