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

    defaultConfig {
        applicationId = "io.github.mbanucu.termux.devicetest"
        minSdk = 24
        targetSdk = 35
        versionCode = 1
        versionName = "1.0"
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

dependencies {
    implementation("io.github.mbanucu:termux-run-command:0.1.0")
}
