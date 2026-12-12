package app.budgieai.android

import java.io.File
import java.io.IOException
import java.net.URL
import javax.net.ssl.HttpsURLConnection
import org.json.JSONException
import org.json.JSONObject

private const val MAX_UPLOAD_BYTES = 128L * 1024 * 1024

internal class ApiFailure(val status: Int, message: String) : IOException(message)

internal fun accountRequest(
    route: String,
    fields: JSONObject? = null,
    token: String? = null,
): JSONObject = budgieRequest(route, if (fields == null) "GET" else "POST", token) { connection ->
    if (fields != null) {
        val body = fields.toString().toByteArray(Charsets.UTF_8)
        connection.setRequestProperty("Content-Type", "application/json")
        connection.doOutput = true
        connection.setFixedLengthStreamingMode(body.size)
        connection.outputStream.use { it.write(body) }
    }
}

internal fun uploadContribution(file: File, token: String): String {
    val size = file.length()
    if (size !in 1..MAX_UPLOAD_BYTES) throw ApiFailure(413, "This video is too large or empty.")
    val id = file.nameWithoutExtension
    val response = budgieRequest("/v1/contributions/$id", "PUT", token) { connection ->
        connection.setRequestProperty("Content-Type", "video/mp4")
        connection.setRequestProperty("X-Budgie-Consent", "training-v1")
        connection.doOutput = true
        connection.setFixedLengthStreamingMode(size)
        file.inputStream().use { input ->
            connection.outputStream.use { output -> input.copyTo(output) }
        }
    }
    val state = response.optString("state")
    if (response.optString("contribution_id") != id || state !in setOf("pending", "approved")) {
        throw IOException("The server didn’t confirm this upload.")
    }
    return state
}

private fun budgieRequest(
    route: String,
    method: String,
    token: String?,
    send: (HttpsURLConnection) -> Unit,
): JSONObject {
    val connection = URL("${BuildConfig.CONTRIBUTION_ORIGIN}$route").openConnection() as HttpsURLConnection
    return try {
        connection.requestMethod = method
        connection.instanceFollowRedirects = false
        connection.connectTimeout = 15_000
        connection.readTimeout = 45_000
        connection.setRequestProperty("Accept", "application/json")
        if (token != null) connection.setRequestProperty("Authorization", "Bearer $token")
        send(connection)
        val status = connection.responseCode
        val stream = if (status in 200..299) connection.inputStream else connection.errorStream
        val body = stream?.bufferedReader(Charsets.UTF_8)?.use { reader ->
            val buffer = CharArray(1024)
            val text = StringBuilder()
            while (text.length <= 4096) {
                val count = reader.read(buffer)
                if (count < 0) break
                text.append(buffer, 0, count)
            }
            text.toString()
        }.orEmpty()
        val result = try {
            JSONObject(body)
        } catch (_: JSONException) {
            if (status in 200..299) throw IOException("Invalid response from BudgieAI.")
            JSONObject()
        }
        if (status !in 200..299) {
            val fallback = when (status) {
                401 -> "Sign in to BudgieAI and try again."
                413 -> "This video is too large. Try making a shorter recording."
                429 -> "Too many requests. Wait a moment and try again."
                else -> "BudgieAI couldn’t complete that request. Try again."
            }
            throw ApiFailure(status, result.optString("error", fallback))
        }
        result
    } finally {
        connection.disconnect()
    }
}
