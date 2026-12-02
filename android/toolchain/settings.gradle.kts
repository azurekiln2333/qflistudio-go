// Standalone Gradle build for the Go cross-app toolchain extension.
//
// Build it with the repository wrapper and this project directory:
//   android/gradlew --project-dir android/toolchain :assembleRelease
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
