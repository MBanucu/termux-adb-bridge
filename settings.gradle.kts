// The on-phone `build.sh` and the Nix flake do not use Gradle. This build is
// for the two reusable library modules, their publication, and the device
// proof host that CI compiles.
pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "termux-run-command"

include(":termux-result")
include(":termux-run-command")

// The on-device refusal proof host. It is an app, not a published library:
// CI compiles it, and `tests/device.sh` installs the debug APK on a phone.
include(":device-host")
