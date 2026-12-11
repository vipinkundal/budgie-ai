package app.budgieai.android

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.media.MediaExtractor
import android.media.MediaFormat
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.camera.core.CameraSelector
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.video.FallbackStrategy
import androidx.camera.video.FileOutputOptions
import androidx.camera.video.Quality
import androidx.camera.video.QualitySelector
import androidx.camera.video.Recorder
import androidx.camera.video.Recording
import androidx.camera.video.VideoCapture
import androidx.camera.video.VideoRecordEvent
import androidx.camera.view.PreviewView
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import java.io.File
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

internal const val MAX_CLIP_SECONDS = 60L

internal enum class CaptureState { Idle, Starting, Recording, Saving }

class MainActivity : ComponentActivity() {
    private val clips by lazy { File(filesDir, "recordings") }
    private val callbackExecutor by lazy { ContextCompat.getMainExecutor(this) }
    private val contributionPrefs by lazy { getSharedPreferences("contributions", MODE_PRIVATE) }
    private var hasPermissions by mutableStateOf(false)
    private var permissionDenied by mutableStateOf(false)
    private var clip by mutableStateOf<File?>(null)
    private var message by mutableStateOf<String?>(null)
    private var cameraReady by mutableStateOf(false)
    private var cameraFailed by mutableStateOf(false)
    private var cameraAttempt by mutableStateOf(0)
    private var state by mutableStateOf(CaptureState.Idle)
    private var elapsedMillis by mutableStateOf(0L)
    private var uploading by mutableStateOf(false)
    private var uploaded by mutableStateOf(false)
    private var contributionCode by mutableStateOf("")
    private var provider: ProcessCameraProvider? = null
    private var preview: Preview? = null
    private var videoCapture: VideoCapture<Recorder>? = null
    private var cameraView: PreviewView? = null
    private var recording: Recording? = null

    private val requestPermissions = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions(),
    ) {
        refreshPermissions()
        permissionDenied = !hasPermissions
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
        )
        refreshPermissions()
        clip = clips.listFiles()?.filter { it.extension == "mp4" && it.length() > 0L }
            ?.maxByOrNull { it.lastModified() }
        uploaded = clip?.name == contributionPrefs.getString("uploaded_clip", "")
        setContent {
            BudgieApp(
                clip = clip,
                hasPermissions = hasPermissions,
                permissionDenied = permissionDenied,
                cameraReady = cameraReady,
                cameraFailed = cameraFailed,
                cameraAttempt = cameraAttempt,
                state = state,
                elapsedMillis = elapsedMillis,
                message = message,
                uploadAvailable = BuildConfig.CONTRIBUTION_ORIGIN.isNotEmpty(),
                uploading = uploading,
                uploaded = uploaded,
                contributionCode = contributionCode,
                onPreview = ::connectCamera,
                onReleasePreview = ::disconnectCamera,
                onRequestPermissions = { requestPermissions.launch(RECORD_PERMISSIONS) },
                onOpenSettings = {
                    startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null)))
                },
                onRetryCamera = { cameraAttempt++ },
                onRecord = ::startRecording,
                onStop = ::stopRecording,
                onDiscard = ::discardClip,
                onUpload = ::contributeClip,
            )
        }
    }

    override fun onResume() {
        super.onResume()
        refreshPermissions()
    }

    override fun onStop() {
        stopRecording()
        super.onStop()
    }

    private fun refreshPermissions() {
        hasPermissions = RECORD_PERMISSIONS.all { checkSelfPermission(it) == PackageManager.PERMISSION_GRANTED }
    }

    private fun connectCamera(view: PreviewView) {
        cameraView = view
        cameraFailed = false
        message = null
        val future = ProcessCameraProvider.getInstance(this)
        future.addListener({
            if (isDestroyed || cameraView !== view) return@addListener
            try {
                val cameraProvider = future.get()
                val cameraPreview = Preview.Builder().build().also { it.surfaceProvider = view.surfaceProvider }
                val recorder = Recorder.Builder()
                    .setQualitySelector(QualitySelector.from(Quality.HD, FallbackStrategy.lowerQualityOrHigherThan(Quality.HD)))
                    .setVideoMimeType(MediaFormat.MIMETYPE_VIDEO_AVC)
                    .setAudioMimeType(MediaFormat.MIMETYPE_AUDIO_AAC)
                    .build()
                val capture = VideoCapture.withOutput(recorder)
                cameraProvider.bindToLifecycle(this, CameraSelector.DEFAULT_BACK_CAMERA, cameraPreview, capture)
                provider = cameraProvider
                preview = cameraPreview
                videoCapture = capture
                cameraReady = true
            } catch (_: Exception) {
                cameraFailed = true
                message = "The rear camera couldn’t start. Close other apps using the camera and try again."
            }
        }, callbackExecutor)
    }

    private fun disconnectCamera(view: PreviewView) {
        if (cameraView !== view) return
        cameraView = null
        stopRecording()
        val activePreview = preview
        val activeCapture = videoCapture
        if (activePreview != null && activeCapture != null) provider?.unbind(activePreview, activeCapture)
        preview = null
        videoCapture = null
        cameraReady = false
    }

    private fun startRecording() {
        val capture = videoCapture ?: return
        if (state != CaptureState.Idle) return
        refreshPermissions()
        if (!hasPermissions || checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) return
        message = null
        elapsedMillis = 0L
        var pending: File? = null
        try {
            check(clips.isDirectory || clips.mkdirs())
            val output = File.createTempFile("recording-", ".pending", clips)
            pending = output
            cameraView?.display?.let { capture.targetRotation = it.rotation }
            val options = FileOutputOptions.Builder(output)
                .setDurationLimitMillis(MAX_CLIP_SECONDS * 1_000)
                .build()
            state = CaptureState.Starting
            recording = capture.output.prepareRecording(this, options)
                .withAudioEnabled()
                .start(callbackExecutor) { event -> handleRecordingEvent(event, output) }
        } catch (_: Exception) {
            pending?.delete()
            state = CaptureState.Idle
            message = "Recording couldn’t start. Check camera and microphone access, then try again."
        }
    }

    private fun stopRecording() {
        val activeRecording = recording ?: return
        if (state == CaptureState.Saving) return
        state = CaptureState.Saving
        activeRecording.stop()
    }

    private fun handleRecordingEvent(event: VideoRecordEvent, pending: File) {
        when (event) {
            is VideoRecordEvent.Start -> if (state != CaptureState.Saving) state = CaptureState.Recording
            is VideoRecordEvent.Status -> elapsedMillis = event.recordingStats.recordedDurationNanos / 1_000_000
            is VideoRecordEvent.Finalize -> {
                recording = null
                state = CaptureState.Idle
                val completed = !event.hasError() || event.error == VideoRecordEvent.Finalize.ERROR_DURATION_LIMIT_REACHED
                val saved = File(clips, "${UUID.randomUUID()}.mp4")
                if (completed && containsVideoAndAudio(pending) && pending.renameTo(saved)) {
                    clip = saved
                    uploaded = false
                } else {
                    pending.delete()
                    message = "The video with sound couldn’t be saved. Try another recording."
                }
            }
        }
    }

    private fun containsVideoAndAudio(file: File): Boolean {
        val extractor = MediaExtractor()
        return try {
            extractor.setDataSource(file.absolutePath)
            val mimeTypes = (0 until extractor.trackCount).map { track ->
                extractor.getTrackFormat(track).getString(MediaFormat.KEY_MIME).orEmpty()
            }
            mimeTypes.any { it.startsWith("video/") } && mimeTypes.any { it.startsWith("audio/") }
        } catch (_: Exception) {
            false
        } finally {
            extractor.release()
        }
    }

    private fun discardClip() {
        if (uploading) return
        val current = clip ?: return
        if (current.delete() || !current.exists()) {
            clip = null
            message = null
            uploaded = false
            contributionPrefs.edit().remove("uploaded_clip").apply()
        } else {
            message = "The recording couldn’t be deleted. Try again."
        }
    }

    private fun contributeClip(code: String) {
        val current = clip ?: return
        if (uploading || uploaded || BuildConfig.CONTRIBUTION_ORIGIN.isEmpty()) return
        uploading = true
        message = null
        contributionCode = code
        lifecycleScope.launch {
            try {
                val problem = withContext(Dispatchers.IO) { uploadContribution(current, code) }
                if (problem == null) {
                    uploaded = true
                    contributionPrefs.edit().putString("uploaded_clip", current.name).apply()
                } else {
                    message = problem
                }
            } finally {
                uploading = false
            }
        }
    }

    private companion object {
        val RECORD_PERMISSIONS = arrayOf(Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO)
    }
}
