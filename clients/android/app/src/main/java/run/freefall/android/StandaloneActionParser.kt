package run.freefall.android

import org.json.JSONObject
import kotlin.math.roundToInt

object StandaloneActionParser {
    private val allowedKeys = setOf(
        "enter", "tab", "space", "escape", "back", "home", "recents",
        "notifications", "quick_settings"
    )

    fun stripMarkdownFences(raw: String): String {
        val noThink = raw
            .replace(Regex("<think>[\\s\\S]*?</think>", RegexOption.IGNORE_CASE), "")
            .replace(Regex("<think>[\\s\\S]*$", RegexOption.IGNORE_CASE), "")
        val trimmed = noThink.trim()
        val fenced = Regex("^```(?:json)?\\s*([\\s\\S]*?)\\s*```$", RegexOption.IGNORE_CASE)
            .find(trimmed)
        if (fenced != null) return fenced.groupValues[1].trim()
        val firstBrace = trimmed.indexOf('{')
        val lastBrace = trimmed.lastIndexOf('}')
        if (firstBrace >= 0 && lastBrace > firstBrace) {
            return trimmed.substring(firstBrace, lastBrace + 1)
        }
        return trimmed
    }

    fun repairJson(raw: String): String {
        val base = stripMarkdownFences(raw)
        try {
            JSONObject(base)
            return base
        } catch (_: Throwable) {
        }
        val sb = StringBuilder(base)
        var inQuotes = false
        var escaped = false
        val stack = ArrayDeque<Char>()
        for (i in base.indices) {
            val c = base[i]
            if (inQuotes) {
                if (escaped) escaped = false
                else if (c == '\\') escaped = true
                else if (c == '"') inQuotes = false
                continue
            }
            when (c) {
                '"' -> inQuotes = true
                '{' -> stack.addLast('}')
                '[' -> stack.addLast(']')
                '}', ']' -> {
                    if (stack.isNotEmpty() && stack.last() == c) {
                        stack.removeLast()
                    }
                }
            }
        }
        if (inQuotes) sb.append('"')
        while (stack.isNotEmpty()) sb.append(stack.removeLast())
        return sb.toString()
    }

    fun parse(
        raw: String,
        nodes: List<UiNodeHint> = emptyList(),
        screenWidth: Int = 1080,
        screenHeight: Int = 2408
    ): ParsedAgentTurn {
        val cleaned = repairJson(raw)
        val root = JSONObject(cleaned)
        val thought = root.optString("thought", "").trim()
        val arr = root.optJSONArray("actions")
            ?: throw IllegalArgumentException("Model JSON missing 'actions' array")
        if (arr.length() == 0) {
            throw IllegalArgumentException("Model returned empty 'actions' array")
        }
        val nodeMap = nodes.associateBy { it.id }
        val result = mutableListOf<StandaloneAction>()
        val limit = minOf(arr.length(), 8)
        for (i in 0 until limit) {
            val obj = arr.optJSONObject(i) ?: continue
            val type = obj.optString("type", "").trim().lowercase()
            when (type) {
                "click", "tap" -> {
                    val targetId = obj.optInt("target_id", -1).takeIf { it > 0 }
                    val node = targetId?.let { nodeMap[it] }
                    val (x, y) = resolveCoords(obj, node, screenWidth, screenHeight)
                    result += StandaloneAction.Click(x, y, targetId, node?.label ?: obj.optString("label", ""))
                }
                "long_press", "long_click" -> {
                    val targetId = obj.optInt("target_id", -1).takeIf { it > 0 }
                    val node = targetId?.let { nodeMap[it] }
                    val (x, y) = resolveCoords(obj, node, screenWidth, screenHeight)
                    result += StandaloneAction.LongPress(x, y)
                }
                "type", "type_text", "input" -> {
                    val text = obj.optString("text", "")
                    if (text.isNotEmpty()) {
                        val targetId = obj.optInt("target_id", -1).takeIf { it > 0 }
                        val submit = obj.optBoolean("submit", obj.optBoolean("press_enter", false))
                        result += StandaloneAction.TypeText(text, submit, targetId)
                    }
                }
                "press_key", "key" -> {
                    val key = obj.optString("key", "").trim().lowercase()
                    if (key in allowedKeys) {
                        result += StandaloneAction.PressKey(key)
                    }
                }
                "scroll", "scroll_down", "scroll_up" -> {
                    val dir = when (type) {
                        "scroll_up" -> "up"
                        "scroll_down" -> "down"
                        else -> obj.optString("direction", "down").lowercase()
                    }
                    result += StandaloneAction.Scroll(if (dir == "up" || dir == "left" || dir == "right") dir else "down")
                }
                "swipe" -> {
                    val x1 = scaleCoord(obj.optDouble("x1", screenWidth * 0.5), screenWidth)
                    val y1 = scaleCoord(obj.optDouble("y1", screenHeight * 0.7), screenHeight)
                    val x2 = scaleCoord(obj.optDouble("x2", screenWidth * 0.5), screenWidth)
                    val y2 = scaleCoord(obj.optDouble("y2", screenHeight * 0.3), screenHeight)
                    val dur = obj.optLong("duration_ms", 300L).coerceIn(80L, 1500L)
                    result += StandaloneAction.Swipe(x1, y1, x2, y2, dur)
                }
                "open_app", "launch_app" -> {
                    val app = obj.optString("app", obj.optString("package", "")).trim()
                    if (app.isNotEmpty()) result += StandaloneAction.OpenApp(app)
                }
                "wait", "sleep" -> {
                    val ms = obj.optLong("ms", 1000L).coerceIn(200L, 5000L)
                    result += StandaloneAction.Wait(ms)
                }
                "done", "finish" -> {
                    val summary = obj.optString("summary", obj.optString("message", "Task completed")).trim()
                    result += StandaloneAction.Done(summary)
                }
                "fail", "error" -> {
                    val reason = obj.optString("reason", obj.optString("message", "Unable to complete task")).trim()
                    result += StandaloneAction.Fail(reason)
                }
            }
        }
        if (result.isEmpty()) {
            throw IllegalArgumentException("No supported actions in response")
        }
        return ParsedAgentTurn(thought, result)
    }

    private fun resolveCoords(
        obj: JSONObject,
        node: UiNodeHint?,
        screenWidth: Int,
        screenHeight: Int
    ): Pair<Float, Float> {
        if (node != null && !obj.has("x") && !obj.has("y")) {
            return node.centerX to node.centerY
        }
        val rawX = obj.optDouble("x", node?.centerX?.toDouble() ?: (screenWidth / 2.0))
        val rawY = obj.optDouble("y", node?.centerY?.toDouble() ?: (screenHeight / 2.0))
        return scaleCoord(rawX, screenWidth) to scaleCoord(rawY, screenHeight)
    }

    /**
     * Supports 0..1 normalized, 0..1000 normalized, or pixel coordinates.
     * If value <= 1.0, scales by screenMax; if value <= 1000 and screenMax > 1100,
     * checks if it was normalized 0..1000 vs pixel, clamping safely to screen bounds.
     */
    private fun scaleCoord(value: Double, maxDim: Int): Float {
        if (value.isNaN() || value.isInfinite()) return (maxDim / 2f)
        val px = when {
            value in 0.0..1.0 -> (value * maxDim).roundToInt().toFloat()
            else -> value.toFloat()
        }
        return px.coerceIn(1f, (maxDim - 1).coerceAtLeast(1).toFloat())
    }
}
