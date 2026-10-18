plugins {
    id("com.android.application")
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

    packaging {
        resources.excludes += setOf("META-INF/*.kotlin_module", "META-INF/versions/**",
                                    "META-INF/INDEX.LIST", "META-INF/DEPENDENCIES")
    }
}

dependencies {
    implementation("com.anthropic:anthropic-java:2.73.0")
    implementation("com.google.android.gms:play-services-code-scanner:16.1.0")
}
