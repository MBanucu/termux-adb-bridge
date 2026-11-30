plugins {
    alias(libs.plugins.android.library) apply false
    alias(libs.plugins.android.application) apply false
}

// The two library modules are published as io.github.mbanucu:<module>:<version>.
// The device-host module is test-only and is not published.
allprojects {
    group = "io.github.mbanucu"
    version = providers.gradleProperty("VERSION_NAME").getOrElse("0.1.0-SNAPSHOT")
}
