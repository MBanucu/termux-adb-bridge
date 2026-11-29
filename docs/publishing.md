# Publishing to Maven Central

The two reusable modules in this repository ship as:

| coordinate | artifact |
|---|---|
| `io.github.mbanucu:termux-result` | JAR, sources, javadoc |
| `io.github.mbanucu:termux-run-command` | AAR, sources, javadoc |

**They are not on Maven Central yet.** Until the first tag is published, neither
coordinate resolves for a consumer, and no dependency snippet in this repository
can be copied into a working build. The first successful `v0.1.0` release makes
them resolvable.

`.github/workflows/release.yml` owns the release. This page is the maintainer's
runbook and the one-time setup.

## The pieces

| piece | what it does |
|---|---|
| `tools/tag-version.sh` | turns `v0.1.0` into `0.1.0`; refuses anything that is not a bare `major.minor.patch` |
| `tools/central-publish.sh` | signs and checksums the Gradle publication, zips one Maven repository, uploads it to the Central Portal, releases the deployment and waits for `PUBLISHED` |
| `.github/workflows/release.yml` | checks the secrets and the tag, runs the tests, builds both publications, imports the key, and drives the script |
| `tests/run.sh` | the tag rule and the portal wait contract, with no secrets, network or JDK |

The version is not written into either module. The root `build.gradle.kts` reads
`VERSION_NAME` (defaulting to `0.1.0-SNAPSHOT` for a local build), and the
workflow passes the tag's version to both modules with
`-PVERSION_NAME=<version>`.

The bundle contains, under `io/github/mbanucu/<artifact>/<version>/`:

```
termux-result-<version>.jar
termux-run-command-<version>.aar
termux-result-<version>.pom
termux-run-command-<version>.pom
termux-result-<version>.module
termux-run-command-<version>.module
termux-result-<version>-sources.jar
termux-run-command-<version>-sources.jar
termux-result-<version>-javadoc.jar
termux-run-command-<version>-javadoc.jar
```

and, for each of those ten files, a `.asc` signature and `.md5`, `.sha1`,
`.sha256` and `.sha512` checksums — including checksums for each `.asc`. One
upload creates one deployment for both coordinates.

## One-time setup

1. **Verified namespace.** Sign in to the [Central Portal](https://central.sonatype.com)
   with GitHub, open **Namespaces**, and verify `io.github.mbanucu`. Signing in
   with the GitHub account that owns the repository usually verifies it
   automatically. An unverified namespace fails every upload. This is the same
   namespace screenstream publishes under.

2. **A signing key.** Central checks every `.asc` against a public key it can
   fetch, so the key must be an RSA key whose public half is on a keyserver.
   Generate it once, offline, and keep it somewhere that survives this
   repository — a lost key cannot be replaced for an already-published
   coordinate:

   ```sh
   gpg --quick-generate-key "Michael Banucu (termux-adb-bridge releases) <michael.banucu@googlemail.com>" rsa4096 sign never
   gpg --list-secret-keys --with-colons | awk -F: '/^fpr/ {print $10; exit}'
   gpg --keyserver keyserver.ubuntu.com --send-keys <fingerprint>
   gpg --armor --export-secret-keys <fingerprint>
   ```

   **Fingerprint.** This repository's release key is
   `553ABBF2DC8BE315FACDECF9F8451961C80B2FCF` (key id
   `F8451961C80B2FCF`), an RSA-4096 sign-only key with no passphrase. Its
   public half is on `hkps://keyserver.ubuntu.com`. The fingerprint is pinned in
   [`release/gpg-fingerprint`](../release/gpg-fingerprint); the workflow refuses
   an imported key that does not match it and prints the pinned value in the run
   summary. This is the key a consumer verifies a downloaded `.asc` against:

   ```sh
   gpg --keyserver hkps://keyserver.ubuntu.com --recv-keys 553ABBF2DC8BE315FACDECF9F8451961C80B2FCF
   gpg --verify termux-result-0.1.0.jar.asc termux-result-0.1.0.jar
   ```

   If the key is rotated, update `release/gpg-fingerprint` in the same pull
   request; the old fingerprint must not stay in the file.

   The CI key must have no passphrase: GitHub secrets cannot hold an empty
   value, there is no terminal to ask, and the workflow does not read a
   passphrase secret. `SIGNING_PASSWORD` is optional and is currently unset; a
   protected key would set it, and the script would use gpg's loopback
   pinentry. A wrong key fails the fingerprint check before the upload rather
   than silently publishing under another identity.

3. **The portal user token.** In the portal, **Account → Generate User Token**
   gives a username and a password. They are not the portal login. This is the
   pair the workflow uses as `MAVEN_CENTRAL_USERNAME` and
   `MAVEN_CENTRAL_PASSWORD`.

4. **The Actions secrets.** In **Settings → Secrets and variables →
   Actions**, create exactly:

   | secret | required | value |
   |---|---|---|
   | `MAVEN_CENTRAL_USERNAME` | yes | the user token's username |
   | `MAVEN_CENTRAL_PASSWORD` | yes | the user token's password |
   | `SIGNING_KEY` | yes | `gpg --armor --export-secret-keys <fingerprint>` |
   | `SIGNING_PASSWORD` | no | the key's passphrase; unset for this key |

   The workflow checks the three required secrets before it runs Gradle. If one
   is absent it stops with one sentence naming the missing secrets — for
   example `the termux-adb-bridge repository needs SIGNING_KEY` — and publishes
   nothing. No secret is echoed or written to a shell trace. The key is imported
   from stdin into a temporary `GNUPGHOME` under `RUNNER_TEMP`, and an
   `if: always()` step deletes that directory even when an earlier step failed.

## Releasing

A tag is the only release input. The workflow also accepts a manual dispatch
with the same tag:

```sh
git switch main
git pull
git tag -a v0.1.0 -m "termux-adb-bridge 0.1.0"
git push origin v0.1.0

# or, without pushing a tag:
gh workflow run release.yml -f tag=v0.1.0
```

On a dispatch, the workflow checks out the `tag` input, not `main`. The tag must
already exist.

The run then:

1. refuses a missing secret, a `-SNAPSHOT`, or a tag such as `v1.2` or
   `v0.1.0-rc1` — all before an upload;
2. runs `:termux-result:test` and `:termux-run-command:test`;
3. builds both release publications into the file repository at
   `build/m2repo` with one version;
4. imports the key into a temporary GPG home;
5. signs and checksums every file, zips the bundle, and uploads it as a
   `USER_MANAGED` deployment;
6. waits for the deployment to reach `VALIDATED`, posts the release, then polls
   through `PUBLISHED` (bounded at 1800 s; Central's own sync is most of it).

A re-run of the same tag is safe. If the portal already has a `VALIDATED`
deployment for the name, the upload step reuses it; if the version is already
`PUBLISHED` or `PUBLISHING`, the script prints `deployment: already-published`
and the workflow uploads and waits for nothing.

To inspect a bundle without publishing, run the build and bundle locally with a
throwaway key outside the workspace:

```sh
./gradlew :termux-result:publishReleasePublicationToStagingRepository \
          :termux-run-command:publishReleasePublicationToStagingRepository \
          -PVERSION_NAME=0.0.0-test
VERSION=0.0.0-test PGP_KEY=<throwaway fingerprint> \
  bash tools/central-publish.sh --bundle
```

Do not use the release key for that. `--upload` alone stages a `USER_MANAGED`
deployment without releasing it; the workflow releases it in the same run.

## When a deployment fails

A version is only spent when the deployment reads `PUBLISHED`.

| what happened | what to do |
|---|---|
| `FAILED` validation | Nothing was published. Read the error on the deployment in the portal, fix it, and re-run the same tag. The version is still available. |
| Upload failed or the run stopped before the upload | Nothing was published. Re-run the same tag; the script refuses a duplicate that already exists. |
| `--wait` timed out | This is **not** a failed release. Run `VERSION=<version> bash tools/central-publish.sh --status <deployment>`; it may still be `PUBLISHING`. Re-run the tag once it settles. |
| Build, test or signing failed | Nothing reached Central. Fix it and re-run the same tag. |
| Deployment is `PUBLISHED` and the content is wrong | The version is permanent. Bump the patch version and release that; never rebuild the same version. |

The deployment id is in the job summary. `--status`, `--publish` and `--wait`
need the same token environment as `--upload`:

```sh
export CENTRAL_USERNAME=... CENTRAL_PASSWORD=...   # or ~/.m2/settings.xml
VERSION=0.1.0 bash tools/central-publish.sh --status <deployment-id>
```

## Published versions are immutable

Maven Central never replaces, edits or deletes a published coordinate. Once
`io.github.mbanucu:termux-result:0.1.0` is `PUBLISHED`, that exact content is
what every consumer gets forever. A fix is `0.1.1`; it is never a re-upload of
`0.1.0`.

The same rule is why the tag has to be a bare `vX.Y.Z`. Central refuses a
suffix such as `-rc1` or `-SNAPSHOT`, and a version that is not the tag would
make the release page and the artifact disagree. Do not move or reuse a tag
after its deployment is `PUBLISHED`.

## Checking without secrets

```sh
bash tests/run.sh
```

runs the tag-to-version table (`v0.1.0` accepted; an empty tag, `v1.2`, four
components, leading zeros, `-rc1` and `-SNAPSHOT` rejected), a bundle test that
signs fake artifacts with a throwaway key in a temporary `GNUPGHOME` and checks
the exact 100-file set, every signature and every checksum, and the
`--publish`/`--wait` contract against a stub `curl` (a fresh `VALIDATING`
upload is released only after `VALIDATED`; `PUBLISHED` is not posted again;
`FAILED` is a refusal; a timeout is a clear error). CI runs the same command,
plus `bash -n` on the scripts, and the module tests and release-assembly tasks
for both modules. CI never has the secrets and never publishes.

## Consumers

Once `v0.1.0` is published:

```kotlin
dependencies {
    implementation("io.github.mbanucu:termux-result:0.1.0")
    implementation("io.github.mbanucu:termux-run-command:0.1.0")
}
```

Before that, a consumer can build the modules from source with the Gradle tasks
in the repository's README, but cannot resolve them from Central.
