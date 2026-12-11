import java.net.URI

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

val contributionOrigin = providers.gradleProperty("budgieContributionOrigin").orElse("").get().trim()
val contributionUri = contributionOrigin.takeIf { it.isNotEmpty() }?.let(::URI)
require(contributionUri == null || (
    contributionUri.scheme == "https" && contributionUri.host != null
        && (contributionUri.port == -1 || contributionUri.port in 1..65535)
        && contributionUri.userInfo == null && contributionUri.query == null
        && contributionUri.fragment == null && contributionUri.rawPath in listOf("", "/")
)) { "budgieContributionOrigin must be an HTTPS origin, such as https://uploads.example.com" }
val contributionBase = contributionUri?.toASCIIString()?.trimEnd('/').orEmpty()

android {
    namespace = "app.budgieai.android"
    compileSdk = 36

    defaultConfig {
        applicationId = "app.budgieai.android"
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        versionName = "0.1.0"
        buildConfigField("String", "CONTRIBUTION_ORIGIN", "\"$contributionBase\"")
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

kotlin {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }
}

dependencies {
    implementation(platform("androidx.compose:compose-bom:2025.10.01"))
    implementation("androidx.activity:activity-compose:1.11.0")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.9.4")

    val cameraX = "1.7.0"
    implementation("androidx.camera:camera-camera2:$cameraX")
    implementation("androidx.camera:camera-lifecycle:$cameraX")
    implementation("androidx.camera:camera-video:$cameraX")
    implementation("androidx.camera:camera-view:$cameraX")

    val media3 = "1.8.0"
    implementation("androidx.media3:media3-exoplayer:$media3")
    implementation("androidx.media3:media3-ui:$media3")
}
