// Pure Android application module for the Go cross-app toolchain extension.
//
// The module holds only native payloads and toolchain data. It contains no
// Flutter, activity, service, receiver, provider or Java/Kotlin source, so the
// merged manifest sets android:hasCode="false" and the APK carries no Dex.
plugins {
    id("com.android.application")
}

android {
    namespace = "com.azurekiln.qfli.go.toolchain"
    compileSdk = 36
    // The pinned NDK matches .github/workflows/native-runtime.yml
    // (ANDROID_NDK_VERSION). The driver and the shared runtime are built with
    // that same NDK so both ABIs stay byte-comparable with the native workflow.
    ndkVersion = "28.2.13676358"

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        applicationId = "com.azurekiln.qfli.go.toolchain"
        // Cross-app execution requires installed-package native directories,
        // which the acceptance gate exercises on API 29 and newer.
        minSdk = 29
        targetSdk = 36
        // Release owners set the toolchain version from the release version.
        versionCode = 1
        versionName = "1.0.0"
        // Revision 1 publishes one universal APK with exactly these two ABIs.
        ndk {
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
    }

    buildFeatures {
        // No generated code: BuildConfig and resValues would create Dex.
        buildConfig = false
        resValues = false
    }

    packaging {
        jniLibs {
            // The installer must extract both native payloads so Next can start
            // the driver from the extension's native directory.
            useLegacyPackaging = true
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            isShrinkResources = false
            // CI produces debug-signed or unsigned packages only. Central
            // release re-signs with the current Next key.
            signingConfig = signingConfigs.getByName("debug")
        }
    }
}
