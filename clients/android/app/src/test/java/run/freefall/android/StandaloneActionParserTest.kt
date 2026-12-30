package run.freefall.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class StandaloneActionParserTest {

    @Test
    fun parsesClickByTargetIdAndNormalizedCoords() {
        val nodes = listOf(
            UiNodeHint(
                id = 7,
                role = "button",
                label = "Search",
                pkg = "com.android.chrome",
                left = 100,
                top = 200,
                right = 300,
                bottom = 260,
                clickable = true,
                editable = false
            )
        )
        val raw = """
            <think>plan</think>
            ```json
            {
              "thought": "Tap search bar and type query",
              "actions": [
                {"type": "click", "target_id": 7},
                {"type": "type", "text": "freefall android", "submit": true}
              ]
            }
            ```
        """.trimIndent()

        val parsed = StandaloneActionParser.parse(raw, nodes, 1080, 2408)
        assertEquals("Tap search bar and type query", parsed.thought)
        assertEquals(2, parsed.actions.size)
        val click = parsed.actions[0] as StandaloneAction.Click
        assertEquals(200f, click.x)
        assertEquals(230f, click.y)
        val type = parsed.actions[1] as StandaloneAction.TypeText
        assertEquals("freefall android", type.text)
        assertTrue(type.submit)
    }

    @Test
    fun repairsTruncatedJsonAndSupportsOpenAppAndDone() {
        val raw = """{"thought":"Launch Chrome","actions":[{"type":"open_app","app":"Chrome"},{"type":"done","summary":"Opened Chrome"}"""
        val parsed = StandaloneActionParser.parse(raw, emptyList(), 1080, 2408)
        assertEquals(2, parsed.actions.size)
        assertTrue(parsed.actions[0] is StandaloneAction.OpenApp)
        assertTrue(parsed.actions[1] is StandaloneAction.Done)
    }
}
