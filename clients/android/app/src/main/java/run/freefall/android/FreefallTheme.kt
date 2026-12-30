package run.freefall.android

import android.graphics.Color
import android.graphics.drawable.GradientDrawable

/**
 * Matches Freefall Desktop (`app/Sources/FreefallClient/UI/Theme.swift`) dark tokens.
 */
object FreefallTheme {
    val canopy: Int = Color.parseColor("#FF7246")
    val canopyHi: Int = Color.parseColor("#FF9C73")
    val canopyDeep: Int = Color.parseColor("#F0582B")
    val canopySoft: Int = Color.parseColor("#29FF7246")

    val sky: Int = Color.parseColor("#7EAFFF")
    val hold: Int = Color.parseColor("#FFBB2E")
    val cutaway: Int = Color.parseColor("#FF5577")
    val landed: Int = Color.parseColor("#38C98B")
    val landedSoft: Int = Color.parseColor("#2438C98B")
    val holdSoft: Int = Color.parseColor("#24FFBB2E")

    val ink: Int = Color.parseColor("#F3F4F7")
    val ink2: Int = Color.parseColor("#A4A9B5")
    val ink3: Int = Color.parseColor("#6D7380")

    val hairline: Int = Color.parseColor("#2B2F3A")
    val hairlineStrong: Int = Color.parseColor("#3E4454")
    val surface: Int = Color.parseColor("#1D1F26")
    val surfaceRaised: Int = Color.parseColor("#252832")
    val surfaceSunken: Int = Color.parseColor("#15171C")
    val stratos: Int = Color.parseColor("#0E1222")

    fun cardDrawable(bg: Int = surface, stroke: Int = hairline, radiusPx: Float = 24f): GradientDrawable =
        GradientDrawable().apply {
            setColor(bg)
            cornerRadius = radiusPx
            setStroke(2, stroke)
        }

    fun pillDrawable(bg: Int, stroke: Int = Color.TRANSPARENT, radiusPx: Float = 18f): GradientDrawable =
        GradientDrawable().apply {
            setColor(bg)
            cornerRadius = radiusPx
            if (stroke != Color.TRANSPARENT) setStroke(2, stroke)
        }
}
