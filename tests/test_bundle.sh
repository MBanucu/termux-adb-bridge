#!/usr/bin/env bash
# The bundle step without Gradle, a JDK or the network: fake artifacts in a
# temporary directory, a throwaway GPG key in a temporary GNUPGHOME, then check
# what Central's validation would read: one repository tree with both modules,
# one .asc per file, and the four checksums for every file and signature.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
version=9.9.9
work=$(mktemp -d "${TMPDIR:-/tmp}/termux-adb-bridge-bundle.XXXXXX")
cleanup() {
    # The test key lives here and nowhere else; remove it with the rest.
    gpgconf --homedir "$work/gnupg" --kill all >/dev/null 2>&1 || true
    rm -rf "$work"
}
trap cleanup EXIT

export GNUPGHOME="$work/gnupg"
mkdir -p "$GNUPGHOME" "$work/repo"
chmod 700 "$GNUPGHOME"
unset PGP_PASSPHRASE || true

# A throwaway signing key: this never touches the real keyring, and its
# fingerprint cannot sign a real release.
gpg --batch --pinentry-mode loopback --passphrase '' \
    --quick-generate-key "termux-adb-bridge tests <tests@example.invalid>" \
    rsa2048 sign never >/dev/null 2>&1
# Read the whole listing first: awk exits at the first fpr, and with pipefail a
# closed pipe would report gpg's SIGPIPE as the failure instead.
keys=$(gpg --list-secret-keys --with-colons)
fpr=$(printf '%s\n' "$keys" | awk -F: '/^fpr/ {print $10; exit}')
[ -n "$fpr" ] || { echo "the throwaway key has no secret material" >&2; exit 1; }

# What the two Gradle publications write, faked: a POM, a JAR or AAR, the
# Gradle .module, sources and javadoc.
for artifact in termux-result termux-run-command; do
    ext=jar
    [ "$artifact" = termux-run-command ] && ext=aar
    dir=$work/repo/io/github/mbanucu/$artifact/$version
    mkdir -p "$dir"
    for suffix in .pom ".$ext" .module -sources.jar -javadoc.jar; do
        printf 'not a real %s, the bundle step only signs it\n' "$suffix" \
            > "$dir/$artifact-$version$suffix"
    done
done

echo "== bundling fake artifacts with a throwaway key $fpr =="
VERSION="$version" REPO_DIR="$work/repo" OUT_DIR="$work/out" PGP_KEY="$fpr" \
    bash "$root/tools/central-publish.sh" --bundle >"$work/bundle.log" 2>&1 \
    || { cat "$work/bundle.log" >&2; exit 1; }

bundle=$work/out/termux-adb-bridge-$version-bundle.zip
[ -f "$bundle" ] || { echo "no bundle at $bundle" >&2; exit 1; }
unzip -q "$bundle" -d "$work/tree"

# The zip is a Maven repository: the first entry is the group's first
# directory, not a wrapper directory named after the bundle.
entries=$(unzip -Z1 "$bundle")
first=$(printf '%s\n' "$entries" | sed -n 1p)
case "$first" in
    io/*) ;;
    *) echo "the bundle's first entry is '$first', expected io/..." >&2; exit 1 ;;
esac

expected="$work/expected.txt"
: >"$expected"
for artifact in termux-result termux-run-command; do
    ext=jar
    [ "$artifact" = termux-run-command ] && ext=aar
    dir=$work/tree/io/github/mbanucu/$artifact/$version
    for suffix in .pom ".$ext" .module -sources.jar -javadoc.jar; do
        name=$artifact-$version$suffix
        [ -f "$dir/$name" ] || { echo "missing $name in the bundle" >&2; exit 1; }
        [ -f "$dir/$name.asc" ] || { echo "missing $name.asc in the bundle" >&2; exit 1; }
        for file in "$name" "$name.asc"; do
            printf '%s\n' "io/github/mbanucu/$artifact/$version/$file" >>"$expected"
            for algorithm in md5 sha1 sha256 sha512; do
                [ -f "$dir/$file.$algorithm" ] \
                    || { echo "missing $file.$algorithm in the bundle" >&2; exit 1; }
                printf '%s\n' "io/github/mbanucu/$artifact/$version/$file.$algorithm" \
                    >>"$expected"
            done
        done
    done
done
sort -o "$expected" "$expected"
printf '%s\n' "$entries" | sort >"$work/actual.txt"
if ! diff -u "$expected" "$work/actual.txt"; then
    echo "the bundle's file set is not ten artifacts with one .asc and four" >&2
    echo "checksums each, and the same for every .asc" >&2
    exit 1
fi
echo "the bundle has $(wc -l <"$work/actual.txt") files: 10 artifacts, 10 signatures, 80 checksums"

# The signature has to verify against the artifact it signs, not just exist.
for artifact in termux-result termux-run-command; do
    ext=jar
    [ "$artifact" = termux-run-command ] && ext=aar
    dir=$work/tree/io/github/mbanucu/$artifact/$version
    for suffix in .pom ".$ext" .module -sources.jar -javadoc.jar; do
        name=$artifact-$version$suffix
        gpg --batch --verify "$dir/$name.asc" "$dir/$name" >/dev/null 2>&1 \
            || { echo "the signature on $name does not verify" >&2; exit 1; }
    done
done
echo "all 10 signatures verify"

# Each checksum names the digest of the file beside it, for the artifacts and
# for their signatures.
for artifact in termux-result termux-run-command; do
    ext=jar
    [ "$artifact" = termux-run-command ] && ext=aar
    dir=$work/tree/io/github/mbanucu/$artifact/$version
    for suffix in .pom ".$ext" .module -sources.jar -javadoc.jar; do
        name=$artifact-$version$suffix
        for file in "$name" "$name.asc"; do
            for algorithm in md5 sha1 sha256 sha512; do
                got=$("${algorithm}sum" "$dir/$file" | cut -d' ' -f1)
                want=$(cat "$dir/$file.$algorithm")
                [ "$got" = "$want" ] || {
                    echo "$file.$algorithm is $want, ${algorithm}sum says $got" >&2
                    exit 1
                }
            done
        done
    done
done
echo "all 80 checksums match the files they name"

# A missing artifact is a failure before signing, not a bundle with a hole.
rm "$work/repo/io/github/mbanucu/termux-result/$version/termux-result-$version-javadoc.jar"
if VERSION="$version" REPO_DIR="$work/repo" OUT_DIR="$work/out-missing" \
        PGP_KEY="$fpr" bash "$root/tools/central-publish.sh" --bundle \
        >"$work/missing.log" 2>&1; then
    echo "a missing javadoc jar was bundled anyway" >&2
    exit 1
fi
grep -q 'missing artifact' "$work/missing.log" || {
    echo "a missing javadoc jar failed without naming it" >&2
    cat "$work/missing.log" >&2
    exit 1
}
echo "a missing artifact fails with the artifact's path"

# A snapshot is refused before any signing or upload.
if VERSION="$version-SNAPSHOT" REPO_DIR="$work/repo" OUT_DIR="$work/out-snap" \
        bash "$root/tools/central-publish.sh" --bundle >"$work/snapshot.log" 2>&1; then
    echo "a -SNAPSHOT version was offered to the bundle step" >&2
    exit 1
fi
grep -q 'not a bare major.minor.patch' "$work/snapshot.log" || {
    echo "a snapshot failed without explaining why" >&2
    cat "$work/snapshot.log" >&2
    exit 1
}
echo "a -SNAPSHOT version is refused before any signing"

echo "bundle test passed"
