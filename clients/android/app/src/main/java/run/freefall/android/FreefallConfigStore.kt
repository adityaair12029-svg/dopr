package run.freefall.android

import android.content.Context

class FreefallConfigStore(context: Context) {
    private val prefs = context.getSharedPreferences("freefall_config", Context.MODE_PRIVATE)

    var mode: AgentMode
        get() = if (prefs.getString("mode", "STANDALONE") == "BRAIN_WS") AgentMode.BRAIN_WS else AgentMode.STANDALONE
        set(value) = prefs.edit().putString("mode", value.name).apply()

    var preset: ProviderPreset
        get() = runCatching {
            ProviderPreset.valueOf(prefs.getString("preset", ProviderPreset.GEMINI.name)!!)
        }.getOrDefault(ProviderPreset.GEMINI)
        set(value) = prefs.edit().putString("preset", value.name).apply()

    var endpointUrl: String
        get() = prefs.getString("endpoint_url", ProviderPreset.GEMINI.defaultUrl).orEmpty()
        set(value) = prefs.edit().putString("endpoint_url", value.trim()).apply()

    var apiKey: String
        get() = prefs.getString("api_key", "").orEmpty()
        set(value) = prefs.edit().putString("api_key", value.trim()).apply()

    var modelId: String
        get() = prefs.getString("model_id", ProviderPreset.GEMINI.defaultModel).orEmpty()
        set(value) = prefs.edit().putString("model_id", value.trim()).apply()

    var brainWsUrl: String
        get() = prefs.getString("brain_ws_url", "ws://127.0.0.1:8765/v1/session").orEmpty()
        set(value) = prefs.edit().putString("brain_ws_url", value.trim()).apply()

    var allowDrive: Boolean
        get() = prefs.getBoolean("allow_drive", true)
        set(value) = prefs.edit().putBoolean("allow_drive", value).apply()

    var confirmEachStep: Boolean
        get() = prefs.getBoolean("confirm_each_step", false)
        set(value) = prefs.edit().putBoolean("confirm_each_step", value).apply()

    var alwaysOnMic: Boolean
        get() = prefs.getBoolean("always_on_mic", false)
        set(value) = prefs.edit().putBoolean("always_on_mic", value).apply()

    var voiceReply: Boolean
        get() = prefs.getBoolean("voice_reply", false)
        set(value) = prefs.edit().putBoolean("voice_reply", value).apply()
}
