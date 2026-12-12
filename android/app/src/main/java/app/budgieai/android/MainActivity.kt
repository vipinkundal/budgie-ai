package app.budgieai.android

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.media.MediaExtractor
import android.media.MediaFormat
import android.net.Uri
import android.os.Bundle
import android.os.SystemClock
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
import java.io.IOException
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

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
    private var uploadState by mutableStateOf<String?>(null)
    private var accountPage by mutableStateOf<AccountPage?>(null)
    private var accountBusy by mutableStateOf(false)
    private var accountMessage by mutableStateOf<String?>(null)
    private var email by mutableStateOf("")
    private var resendAt by mutableStateOf(0L)
    private var session: String? by mutableStateOf(null)
    private var verified by mutableStateOf(false)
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
            statusBarStyle = SystemBarStyle.light(Color.TRANSPARENT, Color.WHITE),
            navigationBarStyle = SystemBarStyle.light(Color.TRANSPARENT, Color.WHITE),
        )
        refreshPermissions()
        clip = clips.listFiles()?.filter { it.extension == "mp4" && it.length() > 0L }
            ?.maxByOrNull { it.lastModified() }
        if (clip?.name == contributionPrefs.getString("review_clip", "")) {
            uploadState = contributionPrefs.getString("review_state", null)
        }
        setContent {
            accountPage?.let { page ->
                AccountScreen(
                    page, email, accountBusy, accountMessage, resendAt,
                    { email = it.take(254) }, ::openAccount, ::submitAccount, ::resendEmail,
                    { accountPage = null },
                )
                return@setContent
            }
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
                uploadState = uploadState,
                signedIn = session != null && verified,
                verified = verified,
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
                onAccount = ::accountAction,
                onCheckUpload = ::checkUpload,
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
                    rememberUploadState(null)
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
            rememberUploadState(null)
        } else {
            message = "The recording couldn’t be deleted. Try again."
        }
    }

    private fun openAccount(page: AccountPage) {
        accountPage = page
        accountMessage = null
    }

    private fun requireVerifiedSession(): String? {
        if (BuildConfig.CONTRIBUTION_ORIGIN.isEmpty()) return null
        if (session != null && verified) return session
        openAccount(if (session == null) AccountPage.Login else AccountPage.Verify)
        return null
    }

    private fun submitAccount(password: String) {
        when (accountPage) {
            AccountPage.Login -> runAccountRequest {
                val result = withContext(Dispatchers.IO) { accountRequest("/v1/login", credentials(password)) }
                session = result.optString("token").takeIf { it.isNotBlank() }
                    ?: throw IOException("BudgieAI didn’t confirm sign-in.")
                verified = result.optBoolean("verified")
                if (verified) accountPage = null else openAccount(AccountPage.Verify)
            }
            AccountPage.Signup -> runAccountRequest {
                val result = withContext(Dispatchers.IO) {
                    val fields = credentials(password)
                    accountRequest("/v1/signup", fields)
                    try {
                        accountRequest("/v1/login", fields)
                    } catch (error: ApiFailure) {
                        if (error.status != 401 && error.status != 429) throw error
                        null
                    }
                }
                session = result?.optString("token")?.takeIf { it.isNotBlank() }
                verified = session != null && result?.optBoolean("verified") == true
                setResendCooldown()
                if (verified) accountPage = null else openAccount(AccountPage.Verify)
            }
            AccountPage.Verify -> {
                val token = session
                if (token == null) {
                    openAccount(AccountPage.Login)
                    accountMessage = "Sign in after confirming your email."
                    return
                }
                runAccountRequest {
                    val result = withContext(Dispatchers.IO) { accountRequest("/v1/account", token = token) }
                    verified = result.optBoolean("verified")
                    if (verified) accountPage = null
                    else accountMessage = "Email is still unverified. Check for the confirmation link."
                }
            }
            AccountPage.Reset -> runAccountRequest {
                withContext(Dispatchers.IO) { accountRequest("/v1/password-reset", credentials()) }
                openAccount(AccountPage.Login)
                accountMessage = "If that email is registered, check your inbox for a reset link."
            }
            null -> Unit
        }
    }

    private fun credentials(password: String? = null): JSONObject = JSONObject().put("email", email.trim()).apply {
        if (password != null) put("password", password)
    }

    private fun setResendCooldown() { resendAt = SystemClock.elapsedRealtime() + 60_000 }

    private fun resendEmail() {
        if (SystemClock.elapsedRealtime() < resendAt) return
        runAccountRequest {
            withContext(Dispatchers.IO) { accountRequest("/v1/resend", credentials()) }
            setResendCooldown()
            accountMessage = "Check your inbox for the confirmation email."
        }
    }

    private fun runAccountRequest(action: suspend () -> Unit) {
        if (accountBusy || uploading) return
        accountBusy = true
        accountMessage = null
        lifecycleScope.launch {
            try {
                action()
            } catch (error: ApiFailure) {
                if (error.status == 401 && accountPage == AccountPage.Verify) {
                    session = null
                    verified = false
                    openAccount(AccountPage.Login)
                }
                accountMessage = error.message
            } catch (_: IOException) {
                accountMessage = "Couldn’t reach BudgieAI. Check your connection and try again."
            } finally {
                accountBusy = false
            }
        }
    }

    private fun accountAction() {
        val token = session
        if (token == null || !verified) {
            requireVerifiedSession()
        } else {
            session = null
            verified = false
            lifecycleScope.launch {
                try {
                    withContext(Dispatchers.IO) { accountRequest("/v1/logout", JSONObject(), token) }
                } catch (_: IOException) {
                    message = "Signed out here. The server could not confirm sign-out."
                }
            }
        }
    }

    private fun rememberUploadState(value: String?) {
        uploadState = value
        contributionPrefs.edit().putString("review_clip", clip?.name).putString("review_state", value).apply()
    }

    private fun contributeClip() {
        val current = clip ?: return
        val token = requireVerifiedSession() ?: return
        runClipRequest {
            rememberUploadState(withContext(Dispatchers.IO) { uploadContribution(current, token) })
        }
    }

    private fun checkUpload() {
        val current = clip ?: return
        val token = requireVerifiedSession() ?: return
        runClipRequest {
            try {
                val result = withContext(Dispatchers.IO) {
                    accountRequest("/v1/contributions/${current.nameWithoutExtension}", token = token)
                }
                rememberUploadState(result.optString("state"))
            } catch (error: ApiFailure) {
                if (error.status != 404) throw error
                rememberUploadState(null)
                message = "This upload was rejected, expired, or belongs to a different account."
            }
        }
    }

    private fun runClipRequest(action: suspend () -> Unit) {
        if (uploading || accountBusy) return
        uploading = true
        message = null
        lifecycleScope.launch {
            try {
                action()
            } catch (error: ApiFailure) {
                if (error.status == 401) {
                    session = null
                    verified = false
                    openAccount(AccountPage.Login)
                } else if (error.status == 403) {
                    verified = false
                    openAccount(AccountPage.Verify)
                }
                message = error.message
            } catch (_: IOException) {
                message = "Couldn’t reach BudgieAI. Check your connection and try again."
            } finally {
                uploading = false
            }
        }
    }

    private companion object {
        val RECORD_PERMISSIONS = arrayOf(Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO)
    }
}
