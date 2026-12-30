package run.freefall.android

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.Intent
import android.graphics.Path
import android.graphics.Rect
import android.os.Bundle
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import org.json.JSONArray
import org.json.JSONObject

class FreefallAccessibilityService : AccessibilityService() {

    companion object {
        @Volatile
        var instance: FreefallAccessibilityService? = null
    }

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) = Unit
    override fun onInterrupt() = Unit

    override fun onDestroy() {
        if (instance === this) instance = null
        super.onDestroy()
    }

    fun tap(x: Float, y: Float): Boolean {
        val path = Path().apply { moveTo(x, y) }
        val stroke = GestureDescription.StrokeDescription(path, 0L, 45L)
        return dispatchGesture(GestureDescription.Builder().addStroke(stroke).build(), null, null)
    }

    fun swipe(x1: Float, y1: Float, x2: Float, y2: Float, durationMs: Long = 300L): Boolean {
        val path = Path().apply {
            moveTo(x1, y1)
            lineTo(x2, y2)
        }
        val stroke = GestureDescription.StrokeDescription(path, 0L, durationMs.coerceIn(50L, 2000L))
        return dispatchGesture(GestureDescription.Builder().addStroke(stroke).build(), null, null)
    }

    fun setTextOnFocused(text: String): Boolean {
        val root = rootInActiveWindow ?: return false
        val focused = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT) ?: return false
        if (focused.isPassword) return false
        val args = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
        }
        return focused.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
    }

    fun longPress(x: Float, y: Float): Boolean {
        val path = Path().apply { moveTo(x, y) }
        val stroke = GestureDescription.StrokeDescription(path, 0L, 650L)
        return dispatchGesture(GestureDescription.Builder().addStroke(stroke).build(), null, null)
    }

    fun scroll(direction: String, screenW: Int, screenH: Int): Boolean {
        val cx = screenW * 0.5f
        val cy = screenH * 0.5f
        return when (direction.lowercase()) {
            "up" -> swipe(cx, screenH * 0.3f, cx, screenH * 0.78f, 320L)
            "left" -> swipe(screenW * 0.8f, cy, screenW * 0.2f, cy, 320L)
            "right" -> swipe(screenW * 0.2f, cy, screenW * 0.8f, cy, 320L)
            else -> swipe(cx, screenH * 0.75f, cx, screenH * 0.25f, 320L)
        }
    }

    fun globalKey(key: String): Boolean = when (key.lowercase()) {
        "escape", "back" -> performGlobalAction(GLOBAL_ACTION_BACK)
        "home" -> performGlobalAction(GLOBAL_ACTION_HOME)
        "recents" -> performGlobalAction(GLOBAL_ACTION_RECENTS)
        "notifications" -> performGlobalAction(GLOBAL_ACTION_NOTIFICATIONS)
        "quick_settings" -> performGlobalAction(GLOBAL_ACTION_QUICK_SETTINGS)
        "enter" -> {
            val focused = rootInActiveWindow?.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
            if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.R && focused != null) {
                focused.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)
            } else {
                false
            }
        }
        else -> false
    }

    fun launchPackage(pkg: String): Boolean {
        val intent = packageManager.getLaunchIntentForPackage(pkg) ?: return false
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        startActivity(intent)
        return true
    }

    /** Dumps interactive nodes; never reads password field values. */
    fun dumpElements(scale: Double): JSONArray {
        val out = JSONArray()
        val root = rootInActiveWindow ?: return out
        var counter = 0
        fun walk(node: AccessibilityNodeInfo?) {
            if (node == null || counter >= 120) return
            val isPw = node.isPassword
            val text = if (isPw) "" else node.text?.toString()?.trim().orEmpty()
            val desc = if (isPw) "" else node.contentDescription?.toString()?.trim().orEmpty()
            val clickable = node.isClickable
            val editable = node.isEditable
            if (clickable || editable || text.isNotEmpty() || desc.isNotEmpty()) {
                val r = Rect()
                node.getBoundsInScreen(r)
                if (r.width() > 0 && r.height() > 0) {
                    counter++
                    val role = when {
                        editable -> "field"
                        clickable -> "button"
                        else -> "text"
                    }
                    val obj = JSONObject()
                        .put("n", counter)
                        .put("role", role)
                        .put("x", (r.left * scale).toInt())
                        .put("y", (r.top * scale).toInt())
                        .put("w", (r.width() * scale).toInt().coerceAtLeast(1))
                        .put("h", (r.height() * scale).toInt().coerceAtLeast(1))
                    if (text.isNotEmpty()) obj.put("title", text.take(120))
                    if (desc.isNotEmpty()) obj.put("label", desc.take(120))
                    if (!node.isEnabled) obj.put("enabled", false)
                    out.put(obj)
                }
            }
            for (i in 0 until node.childCount) {
                walk(node.getChild(i))
            }
        }
        walk(root)
        return out
    }

    /** Dumps interactive nodes in raw screen pixel coordinates for the standalone on-device agent. */
    fun dumpUiHints(): List<UiNodeHint> {
        val out = mutableListOf<UiNodeHint>()
        val root = rootInActiveWindow ?: return out
        var counter = 0
        fun walk(node: AccessibilityNodeInfo?) {
            if (node == null || counter >= 100) return
            val isPw = node.isPassword
            val text = if (isPw) "" else node.text?.toString()?.trim().orEmpty()
            val desc = if (isPw) "" else node.contentDescription?.toString()?.trim().orEmpty()
            val clickable = node.isClickable
            val editable = node.isEditable
            val label = text.ifEmpty { desc }
            if (clickable || editable || label.isNotEmpty()) {
                val r = Rect()
                node.getBoundsInScreen(r)
                if (r.width() > 0 && r.height() > 0) {
                    counter++
                    val role = when {
                        editable -> "field"
                        clickable -> "button"
                        else -> "text"
                    }
                    out += UiNodeHint(
                        id = counter,
                        role = role,
                        label = label.take(80),
                        pkg = node.packageName?.toString().orEmpty(),
                        left = r.left,
                        top = r.top,
                        right = r.right,
                        bottom = r.bottom,
                        clickable = clickable,
                        editable = editable
                    )
                }
            }
            for (i in 0 until node.childCount) {
                walk(node.getChild(i))
            }
        }
        walk(root)
        return out
    }
}
