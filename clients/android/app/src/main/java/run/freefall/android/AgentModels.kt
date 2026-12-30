package run.freefall.android

enum class AgentMode {
    STANDALONE,
    BRAIN_WS
}

enum class AgentPhase(val label: String) {
    IDLE("Ready"),
    OBSERVING("Observing"),
    THINKING("Thinking"),
    ACTING("Working"),
    WAITING_APPROVAL("Waiting for you"),
    LISTENING("Listening"),
    ERROR("Error")
}

enum class ProviderPreset(val label: String, val defaultUrl: String, val defaultModel: String) {
    GEMINI("Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash"),
    NVIDIA("NVIDIA", "https://integrate.api.nvidia.com/v1", "meta/llama-3.2-90b-vision-instruct"),
    OPENROUTER("OpenRouter", "https://openrouter.ai/api/v1", "google/gemini-2.0-flash-001"),
    DEEPSEEK("DeepSeek", "https://api.deepseek.com/v1", "deepseek-chat"),
    POCKETPAL("PocketPal", "http://127.0.0.1:8080/v1", "local-model"),
    CUSTOM("Custom", "https://api.openai.com/v1", "")
}

data class UiNodeHint(
    val id: Int,
    val role: String,
    val label: String,
    val pkg: String,
    val left: Int,
    val top: Int,
    val right: Int,
    val bottom: Int,
    val clickable: Boolean,
    val editable: Boolean
) {
    val centerX: Float get() = (left + right) / 2f
    val centerY: Float get() = (top + bottom) / 2f
}

sealed class StandaloneAction {
    data class Click(val x: Float, val y: Float, val targetId: Int? = null, val label: String = "") : StandaloneAction()
    data class LongPress(val x: Float, val y: Float) : StandaloneAction()
    data class TypeText(val text: String, val submit: Boolean = false, val targetId: Int? = null) : StandaloneAction()
    data class PressKey(val key: String) : StandaloneAction()
    data class Swipe(val x1: Float, val y1: Float, val x2: Float, val y2: Float, val durationMs: Long = 300L) : StandaloneAction()
    data class Scroll(val direction: String) : StandaloneAction()
    data class OpenApp(val appName: String) : StandaloneAction()
    data class Wait(val ms: Long) : StandaloneAction()
    data class Done(val summary: String) : StandaloneAction()
    data class Fail(val reason: String) : StandaloneAction()
}

data class ParsedAgentTurn(
    val thought: String,
    val actions: List<StandaloneAction>
)
