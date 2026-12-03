// Standalone Gradle build for the Go cross-app toolchain extension.
//
// The hosted source-check job installs Gradle 8.14 and builds this project with
// runner-temporary qfliToolchainInputs and qfliToolchainBuildDir properties.
// The build never loads the Flutter plugin loader, so it needs no Flutter SDK,
// no `local.properties` and no Flutter Gradle plugin.
pluginManagement {
    plugins {
        id("com.android.application") version "8.11.1"
    }
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "qfli-go-toolchain"
