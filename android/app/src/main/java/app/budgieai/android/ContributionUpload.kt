package app.budgieai.android

import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import javax.net.ssl.HttpsURLConnection

private const val MAX_UPLOAD_BYTES = 128L * 1024 * 1024

internal fun uploadContribution(file: File, code: String): String? {
    val size = file.length()
    if (size !in 1..MAX_UPLOAD_BYTES) return "This video is too large or empty. Try recording a shorter clip."
    val id = file.nameWithoutExtension
    val connection = URL("${BuildConfig.CONTRIBUTION_ORIGIN}/v1/contributions/$id")
        .openConnection() as HttpsURLConnection
    return try {
        connection.requestMethod = "PUT"
        connection.instanceFollowRedirects = false
        connection.connectTimeout = 15_000
        connection.readTimeout = 45_000
        connection.doOutput = true
        connection.setFixedLengthStreamingMode(size)
        connection.setRequestProperty("Content-Type", "video/mp4")
        connection.setRequestProperty("Authorization", "Bearer $code")
        connection.setRequestProperty("X-Budgie-Consent", "training-v1")
        file.inputStream().use { input ->
            connection.outputStream.use { output -> input.copyTo(output) }
        }
        when (connection.responseCode) {
            HttpURLConnection.HTTP_OK, HttpURLConnection.HTTP_CREATED ->
                if (connection.getHeaderField("X-Budgie-Contribution-Id") == id) null
                else "The server didn’t confirm this upload. Please try again."
            HttpURLConnection.HTTP_UNAUTHORIZED, HttpURLConnection.HTTP_FORBIDDEN ->
                "The contribution code wasn’t accepted. Check it and try again."
            HttpURLConnection.HTTP_ENTITY_TOO_LARGE, 422 ->
                "The server couldn’t accept this video. Try a shorter recording with sound."
            else -> "The server couldn’t save this upload. Please try again."
        }
    } catch (_: IOException) {
        "The upload couldn’t finish. Check your connection and try again."
    } finally {
        connection.disconnect()
    }
}
