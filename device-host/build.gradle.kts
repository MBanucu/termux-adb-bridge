// A deliberately small test host, not a published artifact.
//
// It consumes the released `termux-run-command` coordinate so the proof is
// made through the same API an adopter gets from Maven Central, not through a
// project dependency that could drift with the working tree.
plugins {
    alias(libs.plugins.android.application)
}

android {
    namespace = "io.github.mbanucu.termux.devicetest"
    compileSdk = 35
    buildToolsVersion = libs.versions.buildTools.get()

    defaultConfig {
        applicationId = "io.github.mbanucu.termux.devicetest"
        minSdk = 24
        targetSdk = 35
        versionCode = 1
        versionName = "1.0"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_1_8
        targetCompatibility = JavaVersion.VERSION_1_8
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    lint {
        abortOnError = true
        warningsAsErrors = false
    }
}

// android.test.mock is an optional platform library: its classes are in the
// SDK's optional/android.test.mock.jar, not in android.jar, and the app names
// the device copy with <uses-library> in the manifest. The fake PackageManager
// uses them to report a 0.108.0 Termux without touching the real install.
//
// Resolve the jar through the variant API (`androidComponents`), not the
// deprecated `android.sdkComponents` DSL getter: AGP 8.x failed to construct
// the latter inside a dependencies block. The path matches `compileSdk = 35`.
val testMockJar = androidComponents.sdkComponents.sdkDirectory.map {
    it.file("platforms/android-35/optional/android.test.mock.jar")
}

dependencies {
    implementation("io.github.mbanucu:termux-run-command:0.1.0")

    compileOnly(files(testMockJar))

    androidTestImplementation(libs.androidx.test.ext.junit)
    androidTestImplementation(libs.androidx.test.runner)
}
