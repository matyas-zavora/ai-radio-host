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
        versionName = "0.1-spike"
    }
}
