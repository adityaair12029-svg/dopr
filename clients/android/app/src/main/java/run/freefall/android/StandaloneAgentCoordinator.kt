package run.freefall.android

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.DisplayMetrics
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.atomic.AtomicBoolean

object StandaloneAgentCoordinator {
    interface Listener {
        fun onStateChanged(phase: AgentPhase, status: String, pendingSummary: String?)
        fun onLogAppended(line: String)
        fun onTargetHighlight(x: Float?, y: Float?, label: String?)
    }

    private val mainHandler = Handler(Looper.getMainLooper())
    private val listeners = CopyOnWriteArrayList<Listener>()
    private val logs = mutableListOf<String>()
    private val running = AtomicBoolean(false)
    private val timeFmt = SimpleDateFormat("HH:mm:ss", Locale.US)

    @Volatile
    var phase: AgentPhase = AgentPhase.IDLE
        private set

    @Volatile
    var statusText: String = "Ready"
        private set

    @Volatile
    var pendingSummary: String? = null
        private set

    @Volatile
    var isSpeaking: Boolean = false
        private set

    private var worker: Thread? = null
    private var approvalLatch: CountDownLatch? = null
    @Volatile
    private var approvalDecision: Boolean = false

    private var tts: TextToSpeech? = null
    private var ttsReady = false

    fun addListener(listener: Listener) {
        listeners.addIfAbsent(listener)
        mainHandler.post {
            listener.onStateChanged(phase, statusText, pendingSummary)
        }
    }

    fun removeListener(listener: Listener) {
        listeners.remove(listener)
    }

    fun getLogsSnapshot(): List<String> = synchronized(logs) { logs.toList() }

    fun clearLogs() {
        synchronized(logs) { logs.clear() }
    }

    fun initTts(context: Context) {
        if (tts != null) return
        val appCtx = context.applicationContext
        tts = TextToSpeech(appCtx) { status ->
            if (status == TextToSpeech.SUCCESS) {
                tts?.language = Locale.getDefault()
                ttsReady = true
            }
        }.apply {
            setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                override fun onStart(utteranceId: String?) {
                    updateSpeaking(true)
                }

                override fun onDone(utteranceId: String?) {
                    updateSpeaking(false)
                }

                @Deprecated("Deprecated in Java")
                override fun onError(utteranceId: String?) {
                    updateSpeaking(false)
                }
            })
        }
    }

    private fun updateSpeaking(speaking: Boolean) {
        isSpeaking = speaking
    }

    fun speakIfEnabled(context: Context, text: String) {
        val store = FreefallConfigStore(context)
        if (!store.voiceReply || !ttsReady || text.isBlank()) return
        val clean = text.take(220)
        tts?.speak(clean, TextToSpeech.QUEUE_FLUSH, null, "freefall_${System.currentTimeMillis()}")
    }

    fun isRunning(): Boolean = running.get()

    fun approvePending(allow: Boolean) {
        approvalDecision = allow
        approvalLatch?.countDown()
    }

    fun testEndpoint(context: Context, endpointUrl: String, apiKey: String, modelId: String) {
        log("Testing $endpointUrl ...")
        Thread {
            try {
                val start = System.currentTimeMillis()
                val models = LlmApiClient().fetchModels(endpointUrl, apiKey)
                val elapsed = System.currentTimeMillis() - start
                val hasTarget = modelId.isBlank() || models.any { it == modelId }
                log("Endpoint OK in ${elapsed}ms (${models.size} models, selected match=$hasTarget)")
            } catch (t: Throwable) {
                log("Endpoint check failed: ${t.message}")
            }
        }.start()
    }

    fun startTask(context: Context, goal: String) {
        val appCtx = context.applicationContext
        val store = FreefallConfigStore(appCtx)
        if (goal.isBlank()) {
            log("Please enter a task first.")
            return
        }
        if (store.endpointUrl.isBlank() || store.modelId.isBlank()) {
            log("Set Endpoint URL and Model ID in Settings first.")
            return
        }
        val a11y = FreefallAccessibilityService.instance
        if (a11y == null) {
            log("Enable Accessibility Service first.")
            return
        }

        stopTask(quiet = true)
        if (!running.compareAndSet(false, true)) return

        worker = Thread {
            runLoop(appCtx, store, a11y, goal.trim())
        }.apply {
            name = "freefall-standalone-loop"
            start()
        }
    }

    fun stopTask(quiet: Boolean = false) {
        val wasRunning = running.getAndSet(false)
        approvalDecision = false
        approvalLatch?.countDown()
        worker?.interrupt()
        tts?.stop()
        clearTarget()
        if (wasRunning && !quiet) {
            log("Stopped.")
        }
        updateState(AgentPhase.IDLE, "Ready", null)
    }

    private fun runLoop(
        context: Context,
        store: FreefallConfigStore,
        a11y: FreefallAccessibilityService,
        goal: String
    ) {
        val maxSteps = 30
        val history = mutableListOf<String>()
        val api = LlmApiClient()
        try {
            val dm: DisplayMetrics = context.resources.displayMetrics
            val screenW = dm.widthPixels.coerceAtLeast(1)
            val screenH = dm.heightPixels.coerceAtLeast(1)
            val allowDrive = store.allowDrive
            val confirmEach = store.confirmEachStep

            log("Starting standalone run (${store.modelId}) -> \"$goal\"")
            log("Drive=$allowDrive, ConfirmEach=$confirmEach")

            // Fast local path for simple single-intent navigation commands
            if (allowDrive && !confirmEach) {
                val fastAction = tryFastLocalAction(context, goal)
                if (fastAction != null) {
                    val desc = describeAction(fastAction)
                    updateState(AgentPhase.ACTING, desc, null)
                    log("Fast action: $desc")
                    val ok = executeAction(context, a11y, fastAction, emptyList(), screenW, screenH)
                    val msg = if (ok) "Completed: $desc" else "Failed: $desc"
                    log(msg)
                    speakIfEnabled(context, msg)
                    updateState(AgentPhase.IDLE, "Ready", null)
                    return
                }
            }

            for (step in 1..maxSteps) {
                if (!running.get()) break
                updateState(AgentPhase.OBSERVING, "Step $step/$maxSteps: Observing", null)
                val nodes = a11y.dumpUiHints()
                val jpeg = ScreenCaptureService.instance?.captureJpeg()
                log("Step $step: ${nodes.size} nodes${if (jpeg != null) " + screen frame" else ""}")

                updateState(AgentPhase.THINKING, "Step $step/$maxSteps: Planning", null)
                val turn = api.decideNextActions(
                    baseUrl = store.endpointUrl,
                    apiKey = store.apiKey,
                    model = store.modelId,
                    goal = goal,
                    step = step,
                    maxSteps = maxSteps,
                    screenWidth = screenW,
                    screenHeight = screenH,
                    nodes = nodes,
                    screenshotJpeg = jpeg,
                    history = history
                )
                if (turn.thought.isNotEmpty()) {
                    log("Plan: ${turn.thought}")
                }

                var finished = false
                for (action in turn.actions) {
                    if (!running.get()) break
                    when (action) {
                        is StandaloneAction.Done -> {
                            log("Done: ${action.summary}")
                            speakIfEnabled(context, action.summary)
                            finished = true
                            break
                        }
                        is StandaloneAction.Fail -> {
                            log("Stopped: ${action.reason}")
                            speakIfEnabled(context, action.reason)
                            finished = true
                            break
                        }
                        else -> {
                            val summary = describeAction(action)
                            showTargetForAction(action)
                            if (!allowDrive) {
                                log("[Dry-run] Planned: $summary")
                                history += "dry-run: $summary"
                                finished = true
                                break
                            }
                            if (confirmEach) {
                                val latch = CountDownLatch(1)
                                approvalLatch = latch
                                updateState(AgentPhase.WAITING_APPROVAL, "Approve next action", summary)
                                speakIfEnabled(context, "Approve $summary")
                                latch.await()
                                approvalLatch = null
                                if (!running.get() || !approvalDecision) {
                                    log("Action skipped by user: $summary")
                                    clearTarget()
                                    finished = true
                                    break
                                }
                            }
                            updateState(AgentPhase.ACTING, summary, null)
                            log("Execute: $summary")
                            val ok = executeAction(context, a11y, action, nodes, screenW, screenH)
                            history += "$summary -> ${if (ok) "ok" else "failed"}"
                            Thread.sleep(550)
                            clearTarget()
                        }
                    }
                }
                if (finished) break
                Thread.sleep(650)
            }
            updateState(AgentPhase.IDLE, "Ready", null)
        } catch (_: InterruptedException) {
            log("Run interrupted.")
            updateState(AgentPhase.IDLE, "Ready", null)
        } catch (t: Throwable) {
            log("Error: ${t.message}")
            updateState(AgentPhase.ERROR, t.message ?: "Error", null)
        } finally {
            clearTarget()
            running.set(false)
        }
    }

    private fun tryFastLocalAction(context: Context, goal: String): StandaloneAction? {
        val g = goal.trim().lowercase()
        return when {
            g == "go back" || g == "back" -> StandaloneAction.PressKey("back")
            g == "go home" || g == "home" -> StandaloneAction.PressKey("home")
            g == "open recents" || g == "recents" -> StandaloneAction.PressKey("recents")
            g == "open notifications" || g == "notifications" -> StandaloneAction.PressKey("notifications")
            g == "open quick settings" || g == "quick settings" -> StandaloneAction.PressKey("quick_settings")
            g == "scroll down" -> StandaloneAction.Scroll("down")
            g == "scroll up" -> StandaloneAction.Scroll("up")
            (g.startsWith("open ") || g.startsWith("launch ")) &&
                !g.contains(" and ") && !g.contains(" then ") && !g.contains(",") -> {
                val appQuery = goal.trim().substringAfter(' ').trim()
                if (appQuery.isNotEmpty() && AppLauncherHelper.resolvePackage(context, appQuery) != null) {
                    StandaloneAction.OpenApp(appQuery)
                } else null
            }
            else -> null
        }
    }

    private fun showTargetForAction(action: StandaloneAction) {
        when (action) {
            is StandaloneAction.Click -> emitTarget(action.x, action.y, action.label.ifEmpty { "Tap" })
            is StandaloneAction.LongPress -> emitTarget(action.x, action.y, "Hold")
            is StandaloneAction.Swipe -> emitTarget(action.x1, action.y1, "Swipe")
            else -> clearTarget()
        }
    }

    private fun describeAction(action: StandaloneAction): String = when (action) {
        is StandaloneAction.Click -> "tap(${action.x.toInt()}, ${action.y.toInt()}${if (action.label.isNotEmpty()) " '${action.label}'" else ""})"
        is StandaloneAction.LongPress -> "hold(${action.x.toInt()}, ${action.y.toInt()})"
        is StandaloneAction.TypeText -> "type('${action.text}', submit=${action.submit})"
        is StandaloneAction.PressKey -> "key(${action.key})"
        is StandaloneAction.Scroll -> "scroll(${action.direction})"
        is StandaloneAction.Swipe -> "swipe(${action.x1.toInt()},${action.y1.toInt()} -> ${action.x2.toInt()},${action.y2.toInt()})"
        is StandaloneAction.OpenApp -> "open('${action.appName}')"
        is StandaloneAction.Wait -> "wait(${action.ms}ms)"
        is StandaloneAction.Done -> "done(${action.summary})"
        is StandaloneAction.Fail -> "fail(${action.reason})"
    }

    private fun executeAction(
        context: Context,
        a11y: FreefallAccessibilityService,
        action: StandaloneAction,
        nodes: List<UiNodeHint>,
        screenW: Int,
        screenH: Int
    ): Boolean = when (action) {
        is StandaloneAction.Click -> {
            Thread.sleep(180)
            a11y.tap(action.x, action.y)
        }
        is StandaloneAction.LongPress -> {
            Thread.sleep(180)
            a11y.longPress(action.x, action.y)
        }
        is StandaloneAction.TypeText -> {
            if (action.targetId != null) {
                nodes.firstOrNull { it.id == action.targetId }?.let {
                    emitTarget(it.centerX, it.centerY, "Input")
                    a11y.tap(it.centerX, it.centerY)
                    Thread.sleep(320)
                }
            }
            val typed = a11y.setTextOnFocused(action.text)
            if (typed && action.submit) {
                Thread.sleep(180)
                a11y.globalKey("enter")
            }
            typed
        }
        is StandaloneAction.PressKey -> a11y.globalKey(action.key)
        is StandaloneAction.Scroll -> a11y.scroll(action.direction, screenW, screenH)
        is StandaloneAction.Swipe -> a11y.swipe(action.x1, action.y1, action.x2, action.y2, action.durationMs)
        is StandaloneAction.OpenApp -> {
            val pkg = AppLauncherHelper.resolvePackage(context, action.appName)
            if (pkg != null) a11y.launchPackage(pkg) else {
                log("App not found: ${action.appName}")
                false
            }
        }
        is StandaloneAction.Wait -> {
            Thread.sleep(action.ms)
            true
        }
        is StandaloneAction.Done, is StandaloneAction.Fail -> true
    }

    private fun updateState(newPhase: AgentPhase, status: String, pending: String?) {
        phase = newPhase
        statusText = status
        pendingSummary = pending
        mainHandler.post {
            listeners.forEach { it.onStateChanged(newPhase, status, pending) }
        }
    }

    private fun log(msg: String) {
        val stamped = "[${timeFmt.format(Date())}] $msg"
        synchronized(logs) {
            logs += stamped
            if (logs.size > 160) logs.removeAt(0)
        }
        mainHandler.post {
            listeners.forEach { it.onLogAppended(stamped) }
        }
    }

    private fun emitTarget(x: Float, y: Float, label: String) {
        mainHandler.post {
            listeners.forEach { it.onTargetHighlight(x, y, label) }
        }
    }

    private fun clearTarget() {
        mainHandler.post {
            listeners.forEach { it.onTargetHighlight(null, null, null) }
        }
    }
}
