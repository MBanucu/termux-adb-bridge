plugins {
    alias(libs.plugins.android.library)
    `maven-publish`
    signing
}

android {
    namespace = "io.github.mbanucu.termux"
    compileSdk = 35

    defaultConfig {
        minSdk = 21
        consumerProguardFiles("consumer-rules.pro")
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

    publishing {
        singleVariant("release") {
            withSourcesJar()
        }
    }

    lint {
        abortOnError = true
        warningsAsErrors = false
    }
}

dependencies {
    // TermuxResult appears in the public API (callbacks and receivers), so it
    // must be an `api` dependency, not `implementation`.
    api(project(":termux-result"))
    testImplementation(libs.junit)
}

val isRelease = !version.toString().endsWith("-SNAPSHOT")

afterEvaluate {
    val androidJavadoc = tasks.register<Javadoc>("androidJavadoc") {
        group = "documentation"
        description = "Generates Javadoc for the Android library."
        android.sourceSets.getByName("main").java.srcDirs.forEach { source(it) }
        classpath = files(android.bootClasspath) +
            configurations.getByName("releaseCompileClasspath")
        (options as StandardJavadocDocletOptions).apply {
            addStringOption("Xdoclint:none", "-quiet")
            encoding = "UTF-8"
            charSet = "UTF-8"
        }
        destinationDir = layout.buildDirectory.dir("docs/javadoc").get().asFile
    }

    val javadocJar = tasks.register<Jar>("javadocJar") {
        group = "documentation"
        description = "Packages the Javadoc output for Maven Central."
        dependsOn(androidJavadoc)
        archiveClassifier.set("javadoc")
        from(androidJavadoc.map { it.destinationDir!! })
    }

    publishing {
        publications {
            create<MavenPublication>("release") {
                from(components["release"])
                artifactId = "termux-run-command"
                artifact(javadocJar)

                pom {
                    name.set("Termux Run Command")
                    description.set(
                        "Intent builder, one-shot PendingIntent helper and result adapters " +
                            "for Termux's RUN_COMMAND service"
                    )
                    url.set("https://github.com/MBanucu/termux-adb-bridge")
                    licenses {
                        license {
                            name.set("GNU General Public License v3.0 or later")
                            url.set("https://www.gnu.org/licenses/gpl-3.0-standalone.html")
                        }
                    }
                    developers {
                        developer {
                            id.set("MBanucu")
                            name.set("Michael Banucu")
                            url.set("https://github.com/MBanucu")
                        }
                    }
                    scm {
                        connection.set(
                            "scm:git:https://github.com/MBanucu/termux-adb-bridge.git"
                        )
                        developerConnection.set(
                            "scm:git:ssh://git@github.com/MBanucu/termux-adb-bridge.git"
                        )
                        url.set("https://github.com/MBanucu/termux-adb-bridge")
                    }
                }
            }
        }

        // The release job publishes into the local "staging" repository below
        // and uploads that tree as one signed Central bundle. The "central"
        // repository remains for a manual Gradle publish.
        repositories {
            maven {
                name = "staging"
                // The release workflow builds both modules into this one file
                // repository, then signs and uploads the whole tree as a single
                // Central bundle. It never leaves the runner.
                url = uri(rootProject.layout.buildDirectory.dir("m2repo").get().asFile)
            }
            maven {
                name = "central"
                url = uri(
                    "https://ossrh-staging-api.central.sonatype.com/service/local/staging/deploy/maven2/"
                )
                credentials {
                    username = providers.gradleProperty("centralUsername").orNull
                    password = providers.gradleProperty("centralPassword").orNull
                }
            }
        }
    }

    if (isRelease && providers.gradleProperty("signing.keyId").isPresent) {
        signing {
            sign(publishing.publications["release"])
        }
    }
}
