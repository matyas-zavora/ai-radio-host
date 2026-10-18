plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "dev.zavoram.seguefm"
    compileSdk = 36

    defaultConfig {
        applicationId = "dev.zavoram.SegueFM"
        minSdk = 30          // Android 11: wireless debugging, the media session APIs we use
        targetSdk = 36
        versionCode = 1
        versionName = "0.1-dev"
    }

    buildFeatures { compose = true }
    // the PC app's sounds (jingles, beds, Segue FM station IDs), not a copy
    sourceSets["main"].assets.srcDir("../../radiohost/sounds")

    packaging {
        resources.excludes += setOf("META-INF/*.kotlin_module", "META-INF/versions/**",
                                    "META-INF/INDEX.LIST", "META-INF/DEPENDENCIES")
    }
}

dependencies {
    implementation("com.anthropic:anthropic-java:2.73.0")
    implementation("com.google.android.gms:play-services-code-scanner:16.1.0")
    implementation(platform("androidx.compose:compose-bom:2025.08.00"))
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.activity:activity-compose:1.10.1")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")   // the real org.json: Android's is only a stub in unit tests
}
