package app.budgieai.android

import android.net.Uri
import androidx.camera.view.PreviewView
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.ui.PlayerView
import java.io.File
import java.util.Locale

private val RecordingRed = Color(0xFFAD332A)
internal val Palette = lightColorScheme(
    primary = Color(0xFF234A39),
    onPrimary = Color.White,
    background = Color(0xFFF8F6EE),
    onBackground = Color(0xFF15241B),
    surface = Color(0xFFF3F1E7),
    onSurface = Color(0xFF15241B),
    onSurfaceVariant = Color(0xFF505B4E),
    outline = Color(0xFF697565),
    error = RecordingRed,
)

@Composable
internal fun BudgieApp(
    clip: File?,
    hasPermissions: Boolean,
    permissionDenied: Boolean,
    cameraReady: Boolean,
    cameraFailed: Boolean,
    cameraAttempt: Int,
    state: CaptureState,
    elapsedMillis: Long,
    message: String?,
    uploadAvailable: Boolean,
    uploading: Boolean,
    uploadState: String?,
    signedIn: Boolean,
    verified: Boolean,
    onPreview: (PreviewView) -> Unit,
    onReleasePreview: (PreviewView) -> Unit,
    onRequestPermissions: () -> Unit,
    onOpenSettings: () -> Unit,
    onRetryCamera: () -> Unit,
    onRecord: () -> Unit,
    onStop: () -> Unit,
    onDiscard: () -> Unit,
    onUpload: () -> Unit,
    onAccount: () -> Unit,
    onCheckUpload: () -> Unit,
) {
    var confirmDiscard by remember(clip) { mutableStateOf(false) }
    var confirmContribution by remember(clip) { mutableStateOf(false) }
    var playbackProblem by remember(clip) { mutableStateOf(false) }
    val recording = state == CaptureState.Recording
    MaterialTheme(colorScheme = Palette) {
        Surface(modifier = Modifier.fillMaxSize(), color = Palette.background) {
            BoxWithConstraints(
                Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing),
                contentAlignment = Alignment.Center,
            ) {
                val compactPreview = clip != null && maxHeight >= 560.dp
                val previewHeight = minOf(300.dp, maxWidth * 0.78f)
                Column(
                    Modifier.widthIn(max = 640.dp).fillMaxSize().padding(horizontal = 20.dp, vertical = 12.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically) {
                        Text("BudgieAI", style = MaterialTheme.typography.titleLarge, color = Palette.primary)
                        if (uploadAvailable && !recording) {
                            TextButton(onAccount, enabled = !uploading) { Text(if (signedIn) "Sign out" else "Sign in") }
                        }
                    }
                    Text(
                        if (clip == null) "Record your budgie" else "Review recording",
                        style = MaterialTheme.typography.headlineMedium,
                        fontWeight = FontWeight.SemiBold,
                    )
                    val previewSize = if (compactPreview) Modifier.height(previewHeight) else Modifier.weight(1f)
                    Box(
                        Modifier.fillMaxWidth().then(previewSize)
                            .clip(RoundedCornerShape(16.dp)).background(Palette.surface),
                        contentAlignment = Alignment.Center,
                    ) {
                        when {
                            clip != null -> ClipPlayer(clip) { playbackProblem = true }
                            hasPermissions -> key(cameraAttempt) {
                                CameraPreview(onPreview, onReleasePreview)
                                if (!cameraReady) {
                                    Text(
                                        if (cameraFailed) "Camera unavailable" else "Opening camera…",
                                        Modifier.background(Palette.surface, RoundedCornerShape(12.dp)).padding(12.dp),
                                    )
                                }
                            }
                            else -> Text(
                                "Allow camera and microphone access to record video with sound.",
                                Modifier.widthIn(max = 320.dp).padding(20.dp),
                                textAlign = TextAlign.Center,
                                color = Palette.onSurfaceVariant,
                            )
                        }
                        if (recording) {
                            Surface(
                                Modifier.align(Alignment.TopStart).padding(14.dp),
                                shape = RoundedCornerShape(18.dp),
                                color = Palette.background,
                            ) {
                                Row(
                                    Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                                ) {
                                    Canvas(Modifier.size(8.dp)) { drawCircle(RecordingRed) }
                                    Text("Recording ${formatTime(elapsedMillis)}", style = MaterialTheme.typography.labelLarge)
                                }
                            }
                        }
                    }
                    if (compactPreview) Spacer(Modifier.weight(1f))
                    val error = message ?: if (playbackProblem) "This video couldn’t be played." else null
                    Text(
                        error ?: if (clip == null) "Keep the bird in frame. Records up to $MAX_CLIP_SECONDS seconds with sound."
                        else if (uploadState == "approved") "Approved for training. A copy is saved on this device."
                        else if (uploadState == "pending") "Awaiting bird-content review. A copy is saved on this device."
                        else "Saved on this device.",
                        style = MaterialTheme.typography.bodyMedium,
                        color = if (error == null) Palette.onSurfaceVariant else Palette.error,
                    )
                    if (compactPreview && uploadState == null && error == null) {
                        Text("You choose whether to share this video.", color = Palette.onSurfaceVariant,
                            style = MaterialTheme.typography.bodyMedium)
                    }
                    when {
                        clip != null -> {
                            if (uploadAvailable && uploadState != "approved") {
                                PrimaryAction(
                                    when {
                                        uploading -> "Please wait…"
                                        uploadState == "pending" -> "Check upload status"
                                        else -> "Contribute for training"
                                    },
                                    {
                                        if (uploadState == "pending") onCheckUpload()
                                        else if (verified) confirmContribution = true
                                        else onUpload()
                                    },
                                    enabled = !uploading,
                                )
                            }
                            TextButton(
                                onClick = { confirmDiscard = true },
                                enabled = !uploading,
                                modifier = Modifier.fillMaxWidth().heightIn(min = 50.dp),
                            ) { Text("Discard and retake") }
                        }
                        !hasPermissions -> {
                            PrimaryAction("Allow camera and microphone", onRequestPermissions)
                            if (permissionDenied) {
                                TextButton(onOpenSettings, Modifier.align(Alignment.CenterHorizontally)) {
                                    Text("Open app settings")
                                }
                            }
                        }
                        cameraFailed -> PrimaryAction("Try camera again", onRetryCamera)
                        recording -> PrimaryAction("Stop recording", onStop, stopping = true)
                        state == CaptureState.Saving -> PrimaryAction("Saving video…", onRecord, enabled = false)
                        state == CaptureState.Starting -> PrimaryAction("Starting recording…", onRecord, enabled = false)
                        else -> PrimaryAction("Record video", onRecord, enabled = cameraReady)
                    }
                }
            }
        }
        if (confirmContribution) {
            AlertDialog(
                onDismissRequest = { confirmContribution = false },
                title = { Text("Share this video for training?") },
                text = {
                    Text("BudgieAI will receive the full video and audio for review. Only clips with a bird visible or audible are kept for training. Share footage you have permission to contribute.")
                },
                confirmButton = {
                    TextButton(
                        onClick = {
                            confirmContribution = false
                            onUpload()
                        },
                    ) { Text("Share video") }
                },
                dismissButton = { TextButton({ confirmContribution = false }) { Text("Cancel") } },
            )
        }
        if (confirmDiscard) {
            AlertDialog(
                onDismissRequest = { confirmDiscard = false },
                title = { Text("Discard this recording?") },
                text = {
                    Text(if (uploadState != null) "This deletes the copy on this device. It does not withdraw the upload."
                    else "This will delete the video from this device.")
                },
                confirmButton = {
                    TextButton(onClick = {
                        confirmDiscard = false
                        onDiscard()
                    }) { Text("Discard") }
                },
                dismissButton = { TextButton(onClick = { confirmDiscard = false }) { Text("Keep video") } },
            )
        }
    }
}

@Composable
internal fun PrimaryAction(label: String, action: () -> Unit, enabled: Boolean = true, stopping: Boolean = false) {
    Button(
        onClick = action,
        modifier = Modifier.fillMaxWidth().heightIn(min = 50.dp),
        enabled = enabled,
        colors = if (stopping) ButtonDefaults.buttonColors(containerColor = RecordingRed, contentColor = Color.White)
        else ButtonDefaults.buttonColors(),
    ) { Text(label) }
}

@Composable
private fun CameraPreview(onPreview: (PreviewView) -> Unit, onRelease: (PreviewView) -> Unit) {
    AndroidView(
        factory = { context ->
            PreviewView(context).apply {
                implementationMode = PreviewView.ImplementationMode.COMPATIBLE
                scaleType = PreviewView.ScaleType.FIT_CENTER
                onPreview(this)
            }
        },
        modifier = Modifier.fillMaxSize(),
        onRelease = onRelease,
    )
}

@Composable
private fun ClipPlayer(file: File, onError: () -> Unit) {
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val player = remember(file) {
        ExoPlayer.Builder(context).build().apply {
            setMediaItem(MediaItem.fromUri(Uri.fromFile(file)))
        }
    }
    DisposableEffect(player, owner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_STOP) player.pause()
        }
        val listener = object : Player.Listener {
            override fun onPlayerError(error: PlaybackException) = onError()
        }
        player.addListener(listener)
        owner.lifecycle.addObserver(observer)
        player.prepare()
        onDispose {
            owner.lifecycle.removeObserver(observer)
            player.release()
        }
    }
    AndroidView(
        factory = { PlayerView(it) },
        modifier = Modifier.fillMaxSize(),
        update = { it.player = player },
        onRelease = { it.player = null },
    )
}

private fun formatTime(millis: Long): String {
    val seconds = millis / 1_000
    return String.format(Locale.ROOT, "%02d:%02d", seconds / 60, seconds % 60)
}
