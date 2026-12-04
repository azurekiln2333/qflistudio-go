// Pure Android application module for the Go cross-app toolchain extension.
//
// The module holds only native payloads and toolchain data. It contains no
// Flutter, activity, service, receiver, provider or Java/Kotlin source, so the
// merged manifest sets android:hasCode="false" and the APK carries no Dex.
plugins {
    id("com.android.application")
}

// Package checks stage all inputs under the hosted runner's temporary folder.
// The module cannot build from mutable source-tree JNI or assets directories.
val qfliToolchainInputs = providers.gradleProperty("qfliToolchainInputs").orNull
    ?: error("Pass -PqfliToolchainInputs with the validated staging directory.")
val qfliToolchainBuildDir = providers.gradleProperty("qfliToolchainBuildDir").orNull
    ?: error("Pass -PqfliToolchainBuildDir with a runner-temporary build directory.")
val qfliToolchainDebugKeystore = providers.gradleProperty("qfliToolchainDebugKeystore").orNull
    ?: error("Pass -PqfliToolchainDebugKeystore with the hosted debug keystore.")

layout.buildDirectory.set(file(qfliToolchainBuildDir))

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
            // Preserve the exact runtime bytes validated against the native
            // producer artifact. That producer already strips unneeded symbols.
            keepDebugSymbols += setOf("**/libqfli_toolchain.so", "**/libqfli_go_runtime.so")
        }
    }

    signingConfigs.getByName("debug").apply {
        storeFile = file(qfliToolchainDebugKeystore)
        storePassword = "android"
        keyAlias = "androiddebugkey"
        keyPassword = "android"
    }

    sourceSets {
        getByName("main") {
            jniLibs.setSrcDirs(listOf(file("$qfliToolchainInputs/jniLibs")))
            assets.setSrcDirs(listOf(file("$qfliToolchainInputs/assets")))
        }
    }

    buildTypes {
        release {
            // AGP emits a namespace R class even when this module has no Java
            // or Kotlin sources. R8 removes that unreachable class so the
            // native-only APK contains no classes.dex member.
            isMinifyEnabled = true
            isShrinkResources = false
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"))
            // CI produces debug-signed or unsigned packages only. Central
            // release re-signs with the current Next key.
            signingConfig = signingConfigs.getByName("debug")
        }
    }
}
