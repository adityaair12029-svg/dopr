package run.freefall.android

import android.util.Base64
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

class LlmApiClient {
    private val http = OkHttpClient.Builder()
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .writeTimeout(20, TimeUnit.SECONDS)
        .build()

    private val jsonMedia = "application/json; charset=utf-8".toMediaType()

    private fun normalizeBaseUrl(raw: String): String {
        var u = raw.trim().trimEnd('/')
        if (u.endsWith("/chat/completions")) u = u.removeSuffix("/chat/completions")
        if (u.endsWith("/models")) u = u.removeSuffix("/models")
        return u
    }

    fun fetchModels(baseUrl: String, apiKey: String): List<String> {
        val clean = normalizeBaseUrl(baseUrl)
        val reqBuilder = Request.Builder().url("$clean/models").get()
        if (apiKey.isNotBlank()) {
            reqBuilder.header("Authorization", "Bearer $apiKey")
        }
        http.newCall(reqBuilder.build()).execute().use { resp ->
            val body = resp.body?.string().orEmpty()
            if (!resp.isSuccessful) {
                throw IllegalStateException("HTTP ${resp.code}: ${body.take(240)}")
            }
            val root = JSONObject(body)
            val data = root.optJSONArray("data") ?: JSONArray()
            val ids = mutableListOf<String>()
            for (i in 0 until data.length()) {
                val id = data.optJSONObject(i)?.optString("id", "").orEmpty().trim()
                if (id.isNotEmpty()) ids += id
            }
            return ids.distinct().sortedWith(compareBy<String> { id ->
                val lower = id.lowercase()
                when {
                    lower.contains("embed") || lower.contains("guard") || lower.contains("safety") ||
                        lower.contains("retriever") || lower.contains("parse") || lower.contains("detector") ||
                        lower.contains("calibration") -> 2
                    lower.contains("vision") || lower.contains("vlm") || lower.contains("gemma-3") ||
                        lower.contains("omni") || lower.contains("flash") || lower.contains("gpt-4") -> 0
                    else -> 1
                }
            }.thenBy { it })
        }
    }

    fun decideNextActions(
        baseUrl: String,
        apiKey: String,
        model: String,
        goal: String,
        step: Int,
        maxSteps: Int,
        screenWidth: Int,
        screenHeight: Int,
        nodes: List<UiNodeHint>,
        screenshotJpeg: ByteArray?,
        history: List<String>
    ): ParsedAgentTurn {
        val clean = normalizeBaseUrl(baseUrl)
        val systemPrompt = buildString {
            appendLine("You are Freefall, an autonomous Android phone agent.")
            appendLine("Screen size: ${screenWidth}x${screenHeight} pixels.")
            appendLine("Reply ONLY with a single valid JSON object (no markdown, no explanation outside JSON):")
            appendLine("""{"thought":"short reason","actions":[{"type":"..."}]}""")
            appendLine("Supported actions:")
            appendLine("""- {"type":"open_app","app":"Chrome"}""")
            appendLine("""- {"type":"click","target_id":12} or {"type":"click","x":540,"y":1200}""")
            appendLine("""- {"type":"type","text":"hello","target_id":5,"submit":true}""")
            appendLine("""- {"type":"scroll","direction":"down"} (up|down|left|right)""")
            appendLine("""- {"type":"swipe","x1":540,"y1":1800,"x2":540,"y2":600}""")
            appendLine("""- {"type":"press_key","key":"back"} (back|home|recents|enter|notifications|quick_settings)""")
            appendLine("""- {"type":"wait","ms":1200}""")
            appendLine("""- {"type":"done","summary":"what was achieved"}""")
            appendLine("""- {"type":"fail","reason":"why blocked"}""")
            appendLine("Prefer target_id from the UI Elements list when available. Use 1-3 actions per turn.")
        }

        val uiText = buildString {
            appendLine("Goal: $goal")
            appendLine("Step: $step / $maxSteps")
            val activePkg = nodes.firstOrNull()?.pkg.orEmpty()
            if (activePkg.isNotEmpty()) appendLine("Foreground package: $activePkg")
            if (history.isNotEmpty()) {
                appendLine("Recent steps:")
                history.takeLast(5).forEach { appendLine("- $it") }
            }
            appendLine("UI Elements (${nodes.size}):")
            nodes.take(65).forEach { n ->
                val lbl = n.label.replace("\n", " ").take(60)
                appendLine("[${n.id}] ${n.role} \"$lbl\" (${n.centerX.toInt()},${n.centerY.toInt()})")
            }
        }

        val raw = try {
            callChat(clean, apiKey, model, systemPrompt, uiText, screenshotJpeg)
        } catch (e: IllegalStateException) {
            // Fallback to text-only if a local/text model rejects image_url
            if (screenshotJpeg != null && (e.message?.contains("400") == true || e.message?.contains("image") == true || e.message?.contains("vision") == true)) {
                callChat(clean, apiKey, model, systemPrompt, uiText, null)
            } else {
                throw e
            }
        }
        return StandaloneActionParser.parse(raw, nodes, screenWidth, screenHeight)
    }

    private fun callChat(
        cleanBaseUrl: String,
        apiKey: String,
        model: String,
        systemPrompt: String,
        userText: String,
        screenshotJpeg: ByteArray?
    ): String {
        val messages = JSONArray()
        messages.put(JSONObject().put("role", "system").put("content", systemPrompt))

        val userContent: Any = if (screenshotJpeg != null) {
            val b64 = Base64.encodeToString(screenshotJpeg, Base64.NO_WRAP)
            JSONArray()
                .put(JSONObject().put("type", "text").put("text", userText))
                .put(
                    JSONObject()
                        .put("type", "image_url")
                        .put("image_url", JSONObject().put("url", "data:image/jpeg;base64,$b64"))
                )
        } else {
            userText
        }
        messages.put(JSONObject().put("role", "user").put("content", userContent))

        val payload = JSONObject()
            .put("model", model)
            .put("messages", messages)
            .put("temperature", 0.2)
            .put("max_tokens", 512)

        val reqBuilder = Request.Builder()
            .url("$cleanBaseUrl/chat/completions")
            .post(payload.toString().toRequestBody(jsonMedia))
        if (apiKey.isNotBlank()) {
            reqBuilder.header("Authorization", "Bearer $apiKey")
        }

        http.newCall(reqBuilder.build()).execute().use { resp ->
            val body = resp.body?.string().orEmpty()
            if (!resp.isSuccessful) {
                throw IllegalStateException("HTTP ${resp.code}: ${body.take(260)}")
            }
            val root = JSONObject(body)
            val choices = root.optJSONArray("choices")
                ?: throw IllegalStateException("Missing choices in API response")
            val msg = choices.optJSONObject(0)?.optJSONObject("message")
                ?: throw IllegalStateException("Missing message in API response")
            return msg.optString("content", "").trim()
        }
    }
}
