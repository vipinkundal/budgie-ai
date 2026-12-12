package app.budgieai.android

import android.os.SystemClock
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.autofill.ContentType
import androidx.compose.ui.semantics.contentType
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay

internal enum class AccountPage(val title: String) {
    Login("Sign in"), Signup("Create an account"), Verify("Check your email"), Reset("Reset password"),
}

@Composable
internal fun AccountScreen(
    page: AccountPage,
    email: String,
    busy: Boolean,
    message: String?,
    resendAt: Long,
    onEmailChange: (String) -> Unit,
    onNavigate: (AccountPage) -> Unit,
    onSubmit: (String) -> Unit,
    onResend: () -> Unit,
    onClose: () -> Unit,
) {
    var password by remember(page) { mutableStateOf("") }
    var reveal by remember(page) { mutableStateOf(false) }
    var remaining by remember { mutableStateOf(0L) }
    LaunchedEffect(resendAt) {
        do {
            remaining = ((resendAt - SystemClock.elapsedRealtime() + 999) / 1000).coerceAtLeast(0)
            if (remaining > 0) delay(250)
        } while (remaining > 0)
    }
    BackHandler(!busy, onClose)
    val needsPassword = page == AccountPage.Login || page == AccountPage.Signup
    val validPassword = !needsPassword || password.length >= if (page == AccountPage.Signup) 15 else 1
    MaterialTheme(colorScheme = Palette) {
        Surface(Modifier.fillMaxSize(), color = Palette.background) {
            Box(
                Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).imePadding(),
                contentAlignment = Alignment.TopCenter,
            ) {
                Column(
                    Modifier.widthIn(max = 520.dp).fillMaxWidth().verticalScroll(rememberScrollState())
                        .padding(horizontal = 24.dp, vertical = 32.dp),
                    verticalArrangement = Arrangement.spacedBy(18.dp),
                ) {
                    Text("BudgieAI", style = MaterialTheme.typography.titleLarge, color = Palette.primary)
                    Text(page.title, style = MaterialTheme.typography.headlineLarge, fontWeight = FontWeight.Bold)
                    Text(
                        when (page) {
                            AccountPage.Login -> "Sign in to share your recordings."
                            AccountPage.Signup -> "Verify your email before uploading a clip."
                            AccountPage.Verify -> "Open the confirmation link in your email and enter the account password. Then return here."
                            AccountPage.Reset -> "Enter your email address to request a password reset link."
                        },
                        color = Palette.onSurfaceVariant,
                    )
                    if (page == AccountPage.Verify) {
                        Text(email.replaceBefore('@', email.take(1) + "••••"))
                    } else {
                        OutlinedTextField(
                            value = email,
                            onValueChange = onEmailChange,
                            label = { Text("Email address") },
                            singleLine = true,
                            enabled = !busy,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email),
                            modifier = Modifier.fillMaxWidth().semantics { contentType = ContentType.EmailAddress },
                        )
                    }
                    if (needsPassword) {
                        OutlinedTextField(
                            value = password,
                            onValueChange = { if (it.length <= 128) password = it },
                            label = { Text("Password") },
                            singleLine = true,
                            enabled = !busy,
                            visualTransformation = if (reveal) VisualTransformation.None else PasswordVisualTransformation(),
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                            trailingIcon = { TextButton({ reveal = !reveal }) { Text(if (reveal) "Hide" else "Show") } },
                            supportingText = if (page == AccountPage.Signup) {
                                { Text("Use at least 15 characters.") }
                            } else null,
                            modifier = Modifier.fillMaxWidth().semantics {
                                contentType = if (page == AccountPage.Signup) ContentType.NewPassword else ContentType.Password
                            },
                        )
                    }
                    if (page == AccountPage.Login) {
                        TextButton(
                            { onNavigate(AccountPage.Reset) },
                            Modifier.align(Alignment.End),
                            enabled = !busy,
                        ) { Text("Forgot password?") }
                    }
                    if (message != null) Text(message, color = Palette.onSurface)
                    PrimaryAction(
                        if (busy) "Please wait…" else when (page) {
                            AccountPage.Login -> "Sign in"
                            AccountPage.Signup -> "Create account"
                            AccountPage.Verify -> "Check verification"
                            AccountPage.Reset -> "Send reset link"
                        },
                        { onSubmit(password) },
                        enabled = !busy && validPassword && (page == AccountPage.Verify || email.contains('@')),
                    )
                    if (page == AccountPage.Verify) {
                        TextButton(onResend, Modifier.align(Alignment.CenterHorizontally), enabled = !busy && remaining == 0L) {
                            Text(if (remaining > 0) "Resend in $remaining seconds" else "Resend email")
                        }
                    }
                    TextButton(
                        { onNavigate(if (page == AccountPage.Login || page == AccountPage.Verify) AccountPage.Signup else AccountPage.Login) },
                        Modifier.align(Alignment.CenterHorizontally),
                        enabled = !busy,
                    ) {
                        Text(when (page) {
                            AccountPage.Login -> "Create an account"
                            AccountPage.Verify -> "Change email address"
                            else -> "Back to sign in"
                        })
                    }
                    TextButton(onClose, Modifier.align(Alignment.CenterHorizontally), enabled = !busy) {
                        Text("Back to recording")
                    }
                }
            }
        }
    }
}
