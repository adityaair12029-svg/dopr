package run.freefall.android

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.speech.RecognizerIntent
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat

class MainActivity : AppCompatActivity(), StandaloneAgentCoordinator.Listener {

    private var wsClient: FreefallWsClient? = null
    private lateinit var config: FreefallConfigStore

    private lateinit var readinessBadge: TextView
    private lateinit var readinessDrawer: LinearLayout
    private lateinit var statusSubline: TextView
    private lateinit var logView: TextView
    private lateinit var logScroll: ScrollView
    private lateinit var runBtn: Button
    private lateinit var hudToggleBtn: Button
    private lateinit var taskInput: EditText
    private lateinit var approvalBanner: LinearLayout
    private lateinit var approvalLabel: TextView

    private val micPermissionLauncher =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
            appendLog(if (granted) "Microphone permission granted." else "Microphone permission denied.")
            refreshReadiness()
        }

    private val voiceDictationLauncher =
        registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { res ->
            if (res.resultCode == Activity.RESULT_OK) {
                val spoken = res.data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)?.firstOrNull().orEmpty()
                if (spoken.isNotBlank()) {
                    taskInput.setText(spoken)
                    appendLog("Voice input: $spoken")
                }
            }
        }

    private val captureLauncher =
        registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { res ->
            if (res.resultCode == Activity.RESULT_OK && res.data != null) {
                val svc = Intent(this, ScreenCaptureService::class.java)
                    .putExtra(ScreenCaptureService.EXTRA_RESULT_CODE, res.resultCode)
                    .putExtra(ScreenCaptureService.EXTRA_DATA, res.data)
                startForegroundService(svc)
                appendLog("Screen capture started.")
                refreshReadiness()
            } else {
                appendLog("Screen capture permission denied.")
            }
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        config = FreefallConfigStore(this)
        StandaloneAgentCoordinator.initTts(this)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(FreefallTheme.surfaceSunken)
            setPadding(34, 28, 34, 34)
        }

        // Top bar + readiness pill
        val topBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val titleCol = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val appTitle = TextView(this).apply {
            text = "Freefall"
            setTextColor(FreefallTheme.ink)
            textSize = 21f
            setTypeface(typeface, Typeface.BOLD)
        }
        statusSubline = TextView(this).apply {
            text = "Ready"
            setTextColor(FreefallTheme.ink2)
            textSize = 12f
        }
        titleCol.addView(appTitle)
        titleCol.addView(statusSubline)
        topBar.addView(titleCol, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))

        readinessBadge = TextView(this).apply {
            textSize = 12f
            setPadding(22, 10, 22, 10)
            setOnClickListener {
                readinessDrawer.visibility = if (readinessDrawer.visibility == View.VISIBLE) View.GONE else View.VISIBLE
            }
        }
        topBar.addView(readinessBadge)
        root.addView(topBar)

        readinessDrawer = buildReadinessDrawer()
        root.addView(readinessDrawer)

        // 3-Tab navigation: Agent | Playground | Settings
        val tabAgentBtn = Button(this)
        val tabPlayBtn = Button(this)
        val tabSettingsBtn = Button(this)
        val tabRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            background = FreefallTheme.cardDrawable(FreefallTheme.surface, FreefallTheme.hairline, 20f)
            setPadding(8, 8, 8, 8)
            addView(tabAgentBtn, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            addView(tabPlayBtn, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            addView(tabSettingsBtn, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        }
        root.addView(tabRow, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
            topMargin = 16
        })

        val agentPane = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val playPane = buildPlaygroundPane()
        val settingsPane = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }

        // Agent Pane
        var currentMode = config.mode
        val modeStandaloneBtn = Button(this)
        val modeBrainBtn = Button(this)
        val modeCard = makeCard()
        val modeRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            addView(modeStandaloneBtn, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = 10 })
            addView(modeBrainBtn, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        }
        val activeConfigNote = TextView(this).apply {
            setTextColor(FreefallTheme.ink2)
            textSize = 12f
            setPadding(0, 10, 0, 0)
        }
        modeCard.addView(modeRow)
        modeCard.addView(activeConfigNote)
        agentPane.addView(modeCard)

        // Quick actions strip
        val quickCard = makeCard()
        quickCard.addView(makeLabel("Quick Actions"))
        val quickRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        hudToggleBtn = makeCompactBtn("HUD On", FreefallTheme.surfaceRaised, FreefallTheme.ink) {
            toggleOverlayHud()
        }
        quickRow.addView(
            makeCompactBtn("Browser", FreefallTheme.surfaceRaised, FreefallTheme.ink) {
                taskInput.setText("Open browser and wait for instructions")
                FreefallAccessibilityService.instance?.let { svc ->
                    AppLauncherHelper.resolvePackage(this, "browser")?.let { svc.launchPackage(it) }
                } ?: appendLog("Enable Accessibility first.")
            },
            LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = 8 }
        )
        quickRow.addView(
            makeCompactBtn("Settings", FreefallTheme.surfaceRaised, FreefallTheme.ink) {
                FreefallAccessibilityService.instance?.let { svc ->
                    AppLauncherHelper.resolvePackage(this, "settings")?.let { svc.launchPackage(it) }
                } ?: startActivity(Intent(Settings.ACTION_SETTINGS))
            },
            LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = 8 }
        )
        quickRow.addView(hudToggleBtn, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        quickCard.addView(quickRow)
        agentPane.addView(quickCard)

        // Task composer card
        val taskCard = makeCard()
        taskInput = makeInput("What should Freefall do?", "")
        val taskRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            addView(taskInput, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = 10 })
            addView(
                makeCompactBtn("Mic", FreefallTheme.sky, Color.BLACK) {
                    launchVoicePrompt()
                }
            )
        }
        runBtn = makeBtn("Run Task", FreefallTheme.canopy, Color.BLACK)
        val stopBtn = makeBtn("Stop", FreefallTheme.cutaway, Color.WHITE)
        val runStopRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            addView(runBtn, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 2f).apply { marginEnd = 10 })
            addView(stopBtn, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        }

        // Inline step approval banner
        approvalBanner = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
            background = FreefallTheme.pillDrawable(FreefallTheme.holdSoft, FreefallTheme.hold, 18f)
            setPadding(18, 14, 18, 14)
        }
        approvalLabel = TextView(this).apply {
            setTextColor(FreefallTheme.hold)
            textSize = 12f
            setPadding(0, 0, 0, 8)
        }
        val appBtnRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        appBtnRow.addView(
            makeCompactBtn("Approve", FreefallTheme.landed, Color.BLACK) {
                StandaloneAgentCoordinator.approvePending(true)
            },
            LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = 8 }
        )
        appBtnRow.addView(
            makeCompactBtn("Skip", FreefallTheme.cutaway, Color.WHITE) {
                StandaloneAgentCoordinator.approvePending(false)
            },
            LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        )
        approvalBanner.addView(approvalLabel)
        approvalBanner.addView(appBtnRow)

        taskCard.addView(taskRow)
        taskCard.addView(approvalBanner, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = 10 })
        taskCard.addView(runStopRow, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = 10 })
        agentPane.addView(taskCard)

        // Log console
        val logHeader = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(4, 16, 4, 6)
        }
        logHeader.addView(makeLabel("Live Trace"), LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        logHeader.addView(makeCompactBtn("Clear", FreefallTheme.surface, FreefallTheme.ink2) {
            StandaloneAgentCoordinator.clearLogs()
            logView.text = ""
        })
        agentPane.addView(logHeader)

        logView = TextView(this).apply {
            setTextColor(FreefallTheme.ink2)
            textSize = 11.5f
            typeface = Typeface.MONOSPACE
            setPadding(18, 16, 18, 16)
        }
        logScroll = ScrollView(this).apply {
            background = FreefallTheme.cardDrawable(FreefallTheme.surface, FreefallTheme.hairline, 20f)
            addView(logView)
        }
        agentPane.addView(logScroll, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 420))

        // Settings Pane
        val endpointInput = makeInput("Endpoint URL", config.endpointUrl)
        val apiKeyInput = makeInput("API Key (blank for local PocketPal)", config.apiKey).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        }
        val modelInput = makeInput("Model ID", config.modelId)
        val brainUrlInput = makeInput("Brain WebSocket URL", config.brainWsUrl)

        val providerCard = makeCard()
        providerCard.addView(makeLabel("On-Device Standalone Provider (No PC Required)"))
        val presetGridRow1 = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        val presetGridRow2 = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        ProviderPreset.entries.forEachIndexed { idx, preset ->
            val btn = makeCompactBtn(preset.label, FreefallTheme.surfaceRaised, FreefallTheme.ink) {
                config.preset = preset
                endpointInput.setText(preset.defaultUrl)
                if (preset.defaultModel.isNotEmpty()) modelInput.setText(preset.defaultModel)
                config.endpointUrl = preset.defaultUrl
                config.modelId = modelInput.text.toString().trim()
                appendLog("Preset: ${preset.label}")
                refreshModeNote(activeConfigNote, currentMode)
            }
            val row = if (idx < 3) presetGridRow1 else presetGridRow2
            row.addView(btn, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = 6 })
        }
        providerCard.addView(presetGridRow1)
        providerCard.addView(presetGridRow2, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = 8 })
        providerCard.addView(endpointInput)
        providerCard.addView(apiKeyInput)

        val browseBtn = makeCompactBtn("Browse", FreefallTheme.sky, Color.BLACK) {
            val url = endpointInput.text.toString().trim()
            val key = apiKeyInput.text.toString().trim()
            config.endpointUrl = url
            config.apiKey = key
            appendLog("Fetching models from $url ...")
            Thread {
                try {
                    val models = LlmApiClient().fetchModels(url, key)
                    runOnUiThread {
                        if (models.isEmpty()) appendLog("No models returned.")
                        else showModelPicker(models) { picked ->
                            modelInput.setText(picked)
                            config.modelId = picked
                            appendLog("Selected model: $picked")
                            refreshModeNote(activeConfigNote, currentMode)
                        }
                    }
                } catch (t: Throwable) {
                    runOnUiThread { appendLog("Browse failed: ${t.message}") }
                }
            }.start()
        }
        val testBtn = makeCompactBtn("Test", FreefallTheme.landed, Color.BLACK) {
            val url = endpointInput.text.toString().trim()
            val key = apiKeyInput.text.toString().trim()
            val model = modelInput.text.toString().trim()
            config.endpointUrl = url
            config.apiKey = key
            config.modelId = model
            StandaloneAgentCoordinator.testEndpoint(this, url, key, model)
        }
        val modelRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            addView(modelInput, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = 8 })
            addView(browseBtn, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { marginEnd = 6 })
            addView(testBtn)
        }
        providerCard.addView(modelRow)
        settingsPane.addView(providerCard)

        val brainCard = makeCard()
        brainCard.addView(makeLabel("Freefall Brain Session (Optional PC Link)"))
        brainCard.addView(brainUrlInput)
        settingsPane.addView(brainCard)

        val controlsCard = makeCard()
        controlsCard.addView(makeLabel("Safety & Voice"))
        val driveCheck = makeCheck("Allow Drive mode (touch & type)", config.allowDrive) { config.allowDrive = it }
        val confirmCheck = makeCheck("Confirm each step on HUD before acting", config.confirmEachStep) { config.confirmEachStep = it }
        val micLoopCheck = makeCheck("Always-On Mic when HUD is open", config.alwaysOnMic) { config.alwaysOnMic = it }
        val ttsCheck = makeCheck("Voice Reply (Text-to-Speech)", config.voiceReply) { config.voiceReply = it }
        controlsCard.addView(driveCheck)
        controlsCard.addView(confirmCheck)
        controlsCard.addView(micLoopCheck)
        controlsCard.addView(ttsCheck)
        controlsCard.addView(makeBtn("Save Config", FreefallTheme.canopy, Color.BLACK).apply {
            setOnClickListener {
                config.endpointUrl = endpointInput.text.toString().trim()
                config.apiKey = apiKeyInput.text.toString().trim()
                config.modelId = modelInput.text.toString().trim()
                config.brainWsUrl = brainUrlInput.text.toString().trim()
                appendLog("Saved configuration.")
                refreshModeNote(activeConfigNote, currentMode)
            }
        })
        settingsPane.addView(controlsCard)

        fun applyMode(mode: AgentMode) {
            currentMode = mode
            config.mode = mode
            styleBtn(
                modeStandaloneBtn,
                "Standalone (On-Device)",
                if (mode == AgentMode.STANDALONE) FreefallTheme.canopy else FreefallTheme.surfaceRaised,
                if (mode == AgentMode.STANDALONE) Color.BLACK else FreefallTheme.ink2
            )
            styleBtn(
                modeBrainBtn,
                "Brain (ws://)",
                if (mode == AgentMode.BRAIN_WS) FreefallTheme.sky else FreefallTheme.surfaceRaised,
                if (mode == AgentMode.BRAIN_WS) Color.BLACK else FreefallTheme.ink2
            )
            refreshModeNote(activeConfigNote, mode)
        }
        modeStandaloneBtn.setOnClickListener { applyMode(AgentMode.STANDALONE) }
        modeBrainBtn.setOnClickListener { applyMode(AgentMode.BRAIN_WS) }
        applyMode(currentMode)

        runBtn.setOnClickListener {
            val goal = taskInput.text.toString().trim()
            config.endpointUrl = endpointInput.text.toString().trim()
            config.apiKey = apiKeyInput.text.toString().trim()
            config.modelId = modelInput.text.toString().trim()
            config.brainWsUrl = brainUrlInput.text.toString().trim()
            wsClient?.stop()
            if (currentMode == AgentMode.STANDALONE) {
                StandaloneAgentCoordinator.startTask(applicationContext, goal)
            } else {
                val allowDrive = config.allowDrive
                val modeStr = if (allowDrive) "drive" else "dry-run"
                wsClient = FreefallWsClient(
                    brainUrl = config.brainWsUrl,
                    mode = modeStr,
                    allowDrive = allowDrive,
                    taskText = goal,
                    onLog = { msg -> runOnUiThread { appendLog(msg) } },
                    onConfirm = { summary, reply ->
                        runOnUiThread {
                            AlertDialog.Builder(this@MainActivity)
                                .setTitle("Freefall Confirmation")
                                .setMessage(summary)
                                .setPositiveButton("Allow") { _, _ -> reply(true) }
                                .setNegativeButton("Deny") { _, _ -> reply(false) }
                                .setCancelable(false)
                                .show()
                        }
                    }
                ).also { it.start() }
            }
        }

        stopBtn.setOnClickListener {
            StandaloneAgentCoordinator.stopTask()
            wsClient?.stop()
        }

        fun selectTab(index: Int) {
            agentPane.visibility = if (index == 0) View.VISIBLE else View.GONE
            playPane.visibility = if (index == 1) View.VISIBLE else View.GONE
            settingsPane.visibility = if (index == 2) View.VISIBLE else View.GONE
            styleBtn(tabAgentBtn, "Agent", if (index == 0) FreefallTheme.canopy else Color.TRANSPARENT, if (index == 0) Color.BLACK else FreefallTheme.ink2)
            styleBtn(tabPlayBtn, "Playground", if (index == 1) FreefallTheme.canopy else Color.TRANSPARENT, if (index == 1) Color.BLACK else FreefallTheme.ink2)
            styleBtn(tabSettingsBtn, "Settings", if (index == 2) FreefallTheme.canopy else Color.TRANSPARENT, if (index == 2) Color.BLACK else FreefallTheme.ink2)
        }
        tabAgentBtn.setOnClickListener { selectTab(0) }
        tabPlayBtn.setOnClickListener { selectTab(1) }
        tabSettingsBtn.setOnClickListener { selectTab(2) }
        selectTab(0)

        root.addView(agentPane)
        root.addView(playPane)
        root.addView(settingsPane)

        setContentView(ScrollView(this).apply {
            setBackgroundColor(FreefallTheme.surfaceSunken)
            addView(root)
        })

        StandaloneAgentCoordinator.getLogsSnapshot().forEach { appendLog(it) }
        StandaloneAgentCoordinator.addListener(this)
        refreshReadiness()
    }

    override fun onResume() {
        super.onResume()
        refreshReadiness()
    }

    override fun onDestroy() {
        StandaloneAgentCoordinator.removeListener(this)
        super.onDestroy()
    }

    override fun onStateChanged(phase: AgentPhase, status: String, pendingSummary: String?) {
        statusSubline.text = status
        runBtn.isEnabled = !StandaloneAgentCoordinator.isRunning()
        if (pendingSummary != null) {
            approvalLabel.text = "Confirm action: $pendingSummary"
            approvalBanner.visibility = View.VISIBLE
        } else {
            approvalBanner.visibility = View.GONE
        }
    }

    override fun onLogAppended(line: String) {
        appendLog(line)
    }

    override fun onTargetHighlight(x: Float?, y: Float?, label: String?) = Unit

    private fun buildReadinessDrawer(): LinearLayout {
        val drawer = makeCard()
        drawer.addView(makeLabel("Permissions & Services (Tap badge above to hide)"))
        drawer.addView(makeBtn("1. Enable Accessibility Service", FreefallTheme.surfaceRaised, FreefallTheme.ink).apply {
            setOnClickListener { startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) }
        })
        drawer.addView(makeBtn("2. Start Screen Capture", FreefallTheme.surfaceRaised, FreefallTheme.ink).apply {
            setOnClickListener {
                val mgr = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
                captureLauncher.launch(mgr.createScreenCaptureIntent())
            }
        })
        drawer.addView(makeBtn("3. Allow Floating Overlay HUD", FreefallTheme.surfaceRaised, FreefallTheme.ink).apply {
            setOnClickListener {
                if (!Settings.canDrawOverlays(this@MainActivity)) {
                    startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
                } else {
                    toggleOverlayHud()
                }
            }
        })
        drawer.addView(makeBtn("4. Grant Microphone Permission", FreefallTheme.surfaceRaised, FreefallTheme.ink).apply {
            setOnClickListener { micPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO) }
        })
        return drawer
    }

    private fun buildPlaygroundPane(): LinearLayout {
        val pane = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
        }
        val card = makeCard()
        val preview = TextView(this).apply {
            text = "Canopy Altitude · Dawn"
            setTextColor(FreefallTheme.canopyHi)
            textSize = 18f
            setTypeface(typeface, Typeface.BOLD)
            setPadding(20, 26, 20, 26)
            background = FreefallTheme.pillDrawable(FreefallTheme.stratos, FreefallTheme.canopy, 22f)
        }
        card.addView(makeLabel("Offline Practice Sandbox (safe multi-step testing)"))
        card.addView(preview)

        val moodRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        listOf("Dawn", "Noon", "Dusk", "Night").forEach { mood ->
            moodRow.addView(
                makeCompactBtn(mood, FreefallTheme.surfaceRaised, FreefallTheme.ink) {
                    preview.text = "Canopy Altitude · $mood"
                },
                LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = 6 }
            )
        }
        card.addView(moodRow, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = 12 })

        val noteInput = makeInput("Practice note...", "")
        var saved = false
        val favBtn = makeBtn("Bookmark State", FreefallTheme.surfaceRaised, FreefallTheme.ink).apply {
            setOnClickListener {
                saved = !saved
                text = if (saved) "Bookmarked ★" else "Bookmark State"
                background = FreefallTheme.pillDrawable(if (saved) FreefallTheme.canopySoft else FreefallTheme.surfaceRaised, if (saved) FreefallTheme.canopy else Color.TRANSPARENT, 18f)
            }
        }
        card.addView(noteInput)
        card.addView(makeCheck("Quiet Alerts", true) {})
        card.addView(makeCheck("Flight Lock", false) {})
        card.addView(favBtn)
        pane.addView(card)
        return pane
    }

    private fun refreshReadiness() {
        val a11y = FreefallAccessibilityService.instance != null
        val cap = ScreenCaptureService.instance != null
        val overlay = Settings.canDrawOverlays(this)
        val mic = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        val readyCount = listOf(a11y, cap, overlay, mic).count { it }
        val allReady = readyCount == 4
        readinessBadge.text = "$readyCount/4 Ready"
        readinessBadge.setTextColor(if (allReady) FreefallTheme.landed else FreefallTheme.hold)
        readinessBadge.background = FreefallTheme.pillDrawable(
            if (allReady) FreefallTheme.landedSoft else FreefallTheme.holdSoft,
            if (allReady) FreefallTheme.landed else FreefallTheme.hold,
            24f
        )
        readinessDrawer.visibility = if (allReady) View.GONE else View.VISIBLE
        hudToggleBtn.text = if (FreefallOverlayService.instance != null) "HUD Off" else "HUD On"
    }

    private fun refreshModeNote(note: TextView, mode: AgentMode) {
        note.text = if (mode == AgentMode.STANDALONE) {
            "On-Device · ${config.modelId.ifBlank { "No model selected" }}"
        } else {
            "Desktop Link · ${config.brainWsUrl}"
        }
    }

    private fun toggleOverlayHud() {
        if (!Settings.canDrawOverlays(this)) {
            startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
            return
        }
        if (FreefallOverlayService.instance != null) {
            stopService(Intent(this, FreefallOverlayService::class.java))
            hudToggleBtn.text = "HUD On"
        } else {
            startForegroundService(Intent(this, FreefallOverlayService::class.java))
            hudToggleBtn.text = "HUD Off"
        }
    }

    private fun launchVoicePrompt() {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            micPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
            return
        }
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_PROMPT, "Tell Freefall what to do")
        }
        voiceDictationLauncher.launch(intent)
    }

    private fun showModelPicker(models: List<String>, onPicked: (String) -> Unit) {
        val items = models.toTypedArray()
        AlertDialog.Builder(this)
            .setTitle("Select Model (${models.size})")
            .setItems(items) { _, which -> onPicked(items[which]) }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun makeCard(): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(24, 20, 24, 20)
        background = FreefallTheme.cardDrawable()
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = 14 }
    }

    private fun makeLabel(text: String): TextView = TextView(this).apply {
        this.text = text
        setTextColor(FreefallTheme.ink2)
        textSize = 12f
        setPadding(0, 0, 0, 8)
    }

    private fun makeInput(hintText: String, initial: String): EditText = EditText(this).apply {
        hint = hintText
        setText(initial)
        setTextColor(FreefallTheme.ink)
        setHintTextColor(FreefallTheme.ink3)
        textSize = 13.5f
    }

    private fun makeCheck(label: String, checked: Boolean, onChange: (Boolean) -> Unit): CheckBox = CheckBox(this).apply {
        text = label
        isChecked = checked
        setTextColor(FreefallTheme.ink)
        setOnCheckedChangeListener { _, isChecked -> onChange(isChecked) }
    }

    private fun makeBtn(label: String, bg: Int, fg: Int): Button = Button(this).apply {
        styleBtn(this, label, bg, fg)
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = 10 }
    }

    private fun makeCompactBtn(label: String, bg: Int, fg: Int, onClick: () -> Unit): Button = Button(this).apply {
        styleBtn(this, label, bg, fg)
        textSize = 12f
        minHeight = 0
        setPadding(18, 14, 18, 14)
        setOnClickListener { onClick() }
    }

    private fun styleBtn(btn: Button, label: String, bg: Int, fg: Int) {
        btn.text = label
        btn.setTextColor(fg)
        btn.isAllCaps = false
        btn.background = FreefallTheme.pillDrawable(bg, Color.TRANSPARENT, 18f)
    }

    private fun appendLog(line: String) {
        logView.append("$line\n")
        logScroll.post { logScroll.fullScroll(View.FOCUS_DOWN) }
    }
}
