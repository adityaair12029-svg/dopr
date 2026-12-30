package run.freefall.android

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import java.io.ByteArrayOutputStream

class ScreenCaptureService : Service() {

    companion object {
        const val EXTRA_RESULT_CODE = "result_code"
        const val EXTRA_DATA = "result_data"
        @Volatile
        var instance: ScreenCaptureService? = null
    }

    private var projection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    var frameWidth: Int = 720
        private set
    var frameHeight: Int = 1280
        private set
    var scale: Double = 1.0
        private set

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val code = intent?.getIntExtra(EXTRA_RESULT_CODE, Activity.RESULT_CANCELED)
            ?: Activity.RESULT_CANCELED
        @Suppress("DEPRECATION")
        val data = intent?.getParcelableExtra<Intent>(EXTRA_DATA)
        if (code != Activity.RESULT_OK || data == null) {
            stopSelf()
            return START_NOT_STICKY
        }
        try {
            startForegroundNotification()
            val mgr = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
            val proj = mgr.getMediaProjection(code, data) ?: run {
                stopSelf()
                return START_NOT_STICKY
            }
            proj.registerCallback(object : MediaProjection.Callback() {
                override fun onStop() {
                    if (instance === this@ScreenCaptureService) instance = null
                    virtualDisplay?.release()
                    imageReader?.close()
                    stopSelf()
                }
            }, Handler(Looper.getMainLooper()))
            projection = proj

            val dm = resources.displayMetrics
            scale = if (dm.widthPixels > 1080) 1080.0 / dm.widthPixels else 1.0
            frameWidth = (dm.widthPixels * scale).toInt().coerceAtLeast(1)
            frameHeight = (dm.heightPixels * scale).toInt().coerceAtLeast(1)

            imageReader = ImageReader.newInstance(frameWidth, frameHeight, PixelFormat.RGBA_8888, 2)
            virtualDisplay = proj.createVirtualDisplay(
                "FreefallCapture",
                frameWidth,
                frameHeight,
                dm.densityDpi,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
                imageReader!!.surface,
                null,
                null
            )
            instance = this
        } catch (t: Throwable) {
            android.util.Log.w("FreefallCapture", "Screen capture unavailable: ${t.message}", t)
            if (instance === this) instance = null
            virtualDisplay?.release()
            imageReader?.close()
            projection?.stop()
            stopSelf()
        }
        return START_NOT_STICKY
    }

    fun captureJpeg(): ByteArray? {
        val image = imageReader?.acquireLatestImage() ?: return null
        return try {
            val plane = image.planes[0]
            val pixelStride = plane.pixelStride
            val rowStride = plane.rowStride
            val rowPadding = rowStride - pixelStride * frameWidth
            val bmp = Bitmap.createBitmap(
                frameWidth + rowPadding / pixelStride,
                frameHeight,
                Bitmap.Config.ARGB_8888
            )
            bmp.copyPixelsFromBuffer(plane.buffer)
            val cropped = Bitmap.createBitmap(bmp, 0, 0, frameWidth, frameHeight)
            bmp.recycle()
            val out = ByteArrayOutputStream()
            cropped.compress(Bitmap.CompressFormat.JPEG, 75, out)
            cropped.recycle()
            out.toByteArray()
        } finally {
            image.close()
        }
    }

    override fun onDestroy() {
        if (instance === this) instance = null
        virtualDisplay?.release()
        imageReader?.close()
        projection?.stop()
        super.onDestroy()
    }

    private fun startForegroundNotification() {
        val channelId = "freefall_capture"
        val mgr = getSystemService(NotificationManager::class.java)
        mgr.createNotificationChannel(
            NotificationChannel(channelId, "Freefall Capture", NotificationManager.IMPORTANCE_LOW)
        )
        val note = Notification.Builder(this, channelId)
            .setContentTitle("Freefall Active")
            .setContentText("Sharing screen with Freefall brain")
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .build()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(1001, note, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION)
        } else {
            startForeground(1001, note)
        }
    }
}
