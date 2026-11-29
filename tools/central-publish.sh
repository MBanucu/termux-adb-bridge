#!/usr/bin/env bash
# Publishes io.github.mbanucu:termux-result and
# io.github.mbanucu:termux-run-command to Maven Central as one signed bundle.
#
# The Central Portal accepts a zip laid out as a Maven repository, with a
# signature and four checksums beside every artifact; it needs no Maven or
# Gradle of its own and returns the deployment id the wait loop needs.
#
#   bash tools/central-publish.sh --bundle      # sign, checksum, zip, print the path
#   bash tools/central-publish.sh --upload      # ... and upload a USER_MANAGED
#                                               # deployment; prints "deployment: <id>"
#                                               # or "deployment: already-published"
#   bash tools/central-publish.sh --status <id> # what state is deployment <id> in?
#   bash tools/central-publish.sh --publish <id># wait for VALIDATED, then release it
#   bash tools/central-publish.sh --wait <id>   # release it when needed and block
#                                               # until PUBLISHED
#
# Environment:
#   VERSION            the release version (required; vX.Y.Z is refused)
#   REPO_DIR           the Gradle file repository to read (default: build/m2repo)
#   OUT_DIR            where the bundle is written (default: ./out)
#   PGP_KEY            the signing key (fingerprint or key id); default gpg key
#   PGP_PASSPHRASE     optional; only for a protected key. A key with no
#                      passphrase leaves it unset and needs no prompt.
#   CENTRAL_USERNAME   portal user token username   \  for every action that
#   CENTRAL_PASSWORD   portal user token password   /  talks to the portal; if
#                      unset, they are read from ~/.m2/settings.xml, server
#                      id "central"
#   SETTINGS           a different settings.xml to read that server from
#   CENTRAL_REPO       published repository checked before an upload, so a re-run
#                      reports what is already out instead of failing on it
#   VALIDATE_TIMEOUT   seconds --publish waits for VALIDATED (default 600)
#   WAIT_TIMEOUT       seconds --wait gives the portal (default 1800)
#   WAIT_INTERVAL      seconds between status polls (default 5)
#
# The build is a separate step because it needs a JDK and the Android SDK:
#
#   ./gradlew :termux-result:publishReleasePublicationToStagingRepository \
#             :termux-run-command:publishReleasePublicationToStagingRepository \
#             -PVERSION_NAME=0.1.0
#
# What Central checks, and where it comes from:
#   termux-result-<v>.jar, .pom, .module, -sources.jar, -javadoc.jar
#   termux-run-command-<v>.aar, .pom, .module, -sources.jar, -javadoc.jar
#                                            the Gradle release publications
#   .asc for every file above                gpg; the public key must be on a
#                                            keyserver Central can reach
#   .md5 .sha1 .sha256 .sha512 for each      sha*sum, over the file and its .asc
#   a verified namespace                     one-time, in the portal, for
#                                            io.github.mbanucu
#
# A version on Central is permanent: once published, 0.1.0 belongs to this
# content forever. Publishing a fix means a new version.
set -euo pipefail

here=$(cd "$(dirname "$0")/.." && pwd)
group=io.github.mbanucu
artifact_ids=(termux-result termux-run-command)
portal=${PORTAL:-https://central.sonatype.com}
central_repo=${CENTRAL_REPO:-https://repo1.maven.org/maven2}
settings=${SETTINGS:-$HOME/.m2/settings.xml}
action=${1:-bundle}
version=${VERSION:-}

usage() {
    sed -n '2,34p' "$0" | sed 's/^# \{0,1\}//' >&2
    exit 2
}

if [ -z "$version" ]; then
    echo "VERSION is required, for example VERSION=0.1.0" >&2
    exit 2
fi
# The same rule the workflow uses, so a manual upload cannot spend a version
# Central will refuse (or one that is not a release version).
if ! release_version=$(bash "$here/tools/tag-version.sh" "v$version" 2>/dev/null) \
        || [ "$release_version" != "$version" ]; then
    echo "VERSION=$version is not a bare major.minor.patch; Central refuses" >&2
    echo "anything else, and a version is permanent. See tools/tag-version.sh." >&2
    exit 2
fi

repo=${REPO_DIR:-$here/build/m2repo}
out=${OUT_DIR:-$here/out}
bundle=$out/termux-adb-bridge-$version-bundle.zip
tree=$out/central-bundle

read_credentials() {
    if [ -n "${CENTRAL_USERNAME:-}" ] && [ -n "${CENTRAL_PASSWORD:-}" ]; then
        echo "token: from the environment" >&2
        return 0
    fi
    [ -f "$settings" ] || return 1
    local pair
    pair=$(python3 - "$settings" <<'EOF'
import sys, xml.etree.ElementTree as ET
for server in ET.parse(sys.argv[1]).getroot().iter():
    if server.tag.split('}')[-1] != 'server':
        continue
    fields = {c.tag.split('}')[-1]: (c.text or '').strip() for c in server}
    if fields.get('id') == 'central' and fields.get('username') and fields.get('password'):
        print(fields['username'])
        print(fields['password'])
        break
EOF
)
    [ -n "$pair" ] || return 1
    CENTRAL_USERNAME=$(printf '%s\n' "$pair" | sed -n 1p)
    CENTRAL_PASSWORD=$(printf '%s\n' "$pair" | sed -n 2p)
    echo "token: $settings, server 'central'" >&2
}

# One bundle carries both coordinates, so one upload is one deployment. The
# publication writes the files; this step only signs, checksums and zips what
# Gradle produced.
bundle_release() {
    local artifact ext dir name dest file
    local -a files=()

    for artifact in "${artifact_ids[@]}"; do
        case "$artifact" in
            termux-result) ext=jar ;;
            termux-run-command) ext=aar ;;
        esac
        dir=$repo/${group//.//}/$artifact/$version
        for name in "$artifact-$version.pom" "$artifact-$version.$ext" \
                "$artifact-$version.module" "$artifact-$version-sources.jar" \
                "$artifact-$version-javadoc.jar"; do
            if [ ! -f "$dir/$name" ]; then
                echo "missing artifact: $dir/$name" >&2
                echo "build the publication first, for example:" >&2
                echo "  ./gradlew :termux-result:publishReleasePublicationToStagingRepository" >&2
                echo "            :termux-run-command:publishReleasePublicationToStagingRepository" >&2
                echo "            -PVERSION_NAME=$version" >&2
                exit 1
            fi
            files+=("$dir/$name")
        done
    done

    rm -rf "$tree"
    mkdir -p "$out"
    for file in "${files[@]}"; do
        # Keep the Maven layout: <group path>/<artifact>/<version>/<file>.
        dest=$tree/${file#"$repo/"}
        dest=${dest%/*}
        mkdir -p "$dest"
        cp "$file" "$dest/"
    done

    for tool in gpg md5sum sha1sum sha256sum sha512sum python3 curl; do
        command -v "$tool" >/dev/null || { echo "missing $tool" >&2; exit 1; }
    done

    echo "== termux-adb-bridge $version: signing ${#files[@]} files =="
    local -a sign=(--yes --batch --armor --detach-sign)
    if [ -n "${PGP_KEY:-}" ]; then
        sign+=(-u "$PGP_KEY")
    fi
    if [ -n "${PGP_PASSPHRASE:-}" ]; then
        # A passphrase in the environment means signing can be non-interactive.
        # Without one, gpg is free to use an unprotected key without a prompt.
        sign+=(--pinentry-mode loopback --passphrase-fd 3)
    fi
    for file in "${files[@]}"; do
        dest=$tree/${file#"$repo/"}
        gpg "${sign[@]}" "$dest" 3<<<"${PGP_PASSPHRASE:-}"
        gpg --batch --verify "$dest.asc" "$dest" >/dev/null 2>&1 || {
            echo "the signature on ${dest##*/} does not verify" >&2
            exit 1
        }
    done

    echo "== termux-adb-bridge $version: checksums =="
    for artifact in "${artifact_ids[@]}"; do
        dir=$tree/${group//.//}/$artifact/$version
        for file in "$dir"/*; do
            for algorithm in md5 sha1 sha256 sha512; do
                "${algorithm}sum" "$file" | cut -d' ' -f1 > "$file.$algorithm"
            done
        done
    done

    python3 - "$tree" "$bundle" <<'EOF'
import os, sys, zipfile
root, bundle = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(bundle, 'w', zipfile.ZIP_DEFLATED) as z:
    for base, _, names in os.walk(root):
        for name in sorted(names):
            path = os.path.join(base, name)
            z.write(path, os.path.relpath(path, root))
EOF

    local count
    count=$(find "$tree" -type f | wc -l)
    echo "built $bundle ($count files, $(wc -c < "$bundle") bytes)"
}

portal_auth() {
    printf '%s:%s' "$CENTRAL_USERNAME" "$CENTRAL_PASSWORD" | base64 | tr -d '\n'
}

# /publisher/status answers 500 for deployments it has, so read the list: the
# deployment's own GET is for the portal's UI, not for this question.
status() {
    local want=$1
    local listed
    listed=$(curl --fail --silent --show-error -H "Authorization: Bearer $auth" \
        "$portal/api/v1/publisher/deployments")
    printf '%s' "$listed" | python3 -c '
import json, sys
want = sys.argv[1]
data = json.load(sys.stdin)
items = data if isinstance(data, list) else data.get("deployments") or []
for item in items:
    if item.get("deploymentId") == want:
        print((item.get("deploymentState") or "UNKNOWN"),
              (item.get("deploymentName") or "-"))
        break
else:
    print("UNKNOWN -")
' "$want"
}

# A USER_MANAGED deployment that reached VALIDATED waits for exactly this: a
# POST to the deployment itself. 204 means it is now PUBLISHING.
release() {
    local target=$1
    curl --fail --silent --show-error -X POST \
        -H "Authorization: Bearer $auth" \
        "$portal/api/v1/publisher/deployment/$target"
}

case "$action" in
    --bundle)
        bundle_release
        echo "$bundle"
        exit 0
        ;;
    --upload)
        bundle_release
        read_credentials || {
            echo "no token: set CENTRAL_USERNAME/CENTRAL_PASSWORD, or add a server" >&2
            echo "named 'central' to $settings; see docs/publishing.md" >&2
            exit 1
        }
        auth=$(portal_auth)
        deployment_name=termux-adb-bridge-$version
        existing_id=""
        existing_state=""
        found=$(curl --fail --silent --show-error \
            -H "Authorization: Bearer $auth" \
            "$portal/api/v1/publisher/deployments" | python3 -c '
import json, sys
want = sys.argv[1]
data = json.load(sys.stdin)
items = data if isinstance(data, list) else data.get("deployments") or []
for item in items:
    if item.get("deploymentName") == want and item.get("deploymentState") in (
            "PUBLISHED", "PUBLISHING", "VALIDATED"):
        print(item.get("deploymentId"), item.get("deploymentState"))
        break
' "$deployment_name" || true)
        existing_id=${found%% *}
        existing_state=${found#* }
        case "$existing_state" in
            PUBLISHED|PUBLISHING)
                echo "== $deployment_name: $existing_state as deployment $existing_id =="
                echo "deployment: already-published"
                exit 0
                ;;
            VALIDATED)
                # Uploaded and validated by an earlier run that never released
                # it: hand the deployment back so --wait can finish the job.
                echo "== $deployment_name: VALIDATED as deployment $existing_id, not uploading again =="
                echo "deployment: $existing_id"
                exit 0
                ;;
        esac
        if [ -z "$existing_state" ]; then
            published=1
            for artifact in "${artifact_ids[@]}"; do
                code=$(curl --silent --output /dev/null --max-time 20 \
                    --write-out '%{http_code}' \
                    "$central_repo/${group//.//}/$artifact/$version/$artifact-$version.pom" || true)
                [ "$code" = 200 ] || published=0
            done
            if [ "$published" -eq 1 ]; then
                echo "== $deployment_name: already published, nothing to upload =="
                echo "deployment: already-published"
                exit 0
            fi
        fi
        echo "== $deployment_name: uploading =="
        response=$(curl --fail --silent --show-error \
            -H "Authorization: Bearer $auth" \
            -F "bundle=@$bundle;filename=$deployment_name-bundle.zip" \
            "$portal/api/v1/publisher/upload?name=$deployment_name&publishingType=USER_MANAGED") \
            || { echo "the portal refused the upload; nothing was published" >&2; exit 1; }
        if [ -z "$response" ]; then
            echo "the portal returned no deployment id; nothing was published" >&2
            exit 1
        fi
        echo "deployment: $response"
        echo "validation takes a few minutes; release it with:"
        echo "  VERSION=$version bash $0 --publish $response"
        exit 0
        ;;
    --status|--publish|--wait)
        id=${2:-}
        if [ -z "$id" ]; then
            usage
        fi
        read_credentials || {
            echo "no token: set CENTRAL_USERNAME/CENTRAL_PASSWORD, or add a server" >&2
            echo "named 'central' to $settings" >&2
            exit 1
        }
        auth=$(portal_auth)
        ;;
    *)
        usage
        ;;
esac

if [ "$action" = --status ]; then
    fields=$(status "$id")
    echo "deployment $id: ${fields%% *} (${fields#* })"
    exit 0
fi

# --publish is the release step for a fresh upload: a deployment that is still
# VALIDATING rejects the POST, so wait for VALIDATED first. A re-run whose
# deployment is already PUBLISHED or PUBLISHING is done; FAILED is a refusal.
if [ "$action" = --publish ]; then
    deadline=$((SECONDS + ${VALIDATE_TIMEOUT:-600}))
    interval=${WAIT_INTERVAL:-5}
    while :; do
        fields=$(status "$id")
        state=${fields%% *}
        name=${fields#* }
        case "$state" in
            VALIDATED)
                release "$id"
                echo "deployment $id is publishing ($name)"
                exit 0
                ;;
            PUBLISHED|PUBLISHING)
                echo "deployment $id is already $state ($name)"
                exit 0
                ;;
            FAILED)
                echo "deployment $id FAILED validation; nothing was published: $name" >&2
                echo "the portal lists the errors for this deployment" >&2
                exit 1
                ;;
        esac
        if [ "$SECONDS" -ge "$deadline" ]; then
            echo "deployment $id is still $state after ${VALIDATE_TIMEOUT:-600}s" >&2
            echo "check it with: VERSION=$version bash $0 --status $id" >&2
            exit 1
        fi
        echo "deployment $id: $state"
        sleep "$interval"
    done
fi

# --wait: a version is only usable once its deployment reads PUBLISHED, and a
# re-run whose version already is PUBLISHED must report that instead of
# spinning until the timeout. A VALIDATED deployment is released here too, so a
# run that lost its --publish step can still finish. 1800 s is at least twice
# the worst wait observed for this account (a Maven deployment took 566 s from
# VALIDATED to PUBLISHED); nearly all of it is Central syncing.
started=$SECONDS
wait_for=${WAIT_TIMEOUT:-1800}
delay=${WAIT_INTERVAL:-5}
while :; do
    fields=$(status "$id")
    state=${fields%% *}
    name=${fields#* }
    case "$state" in
        PUBLISHED)
            echo "deployment $id is PUBLISHED after $((SECONDS - started))s ($name)"
            exit 0
            ;;
        FAILED)
            echo "deployment $id FAILED validation; nothing was published: $name" >&2
            echo "the portal lists the errors for this deployment" >&2
            exit 1
            ;;
        VALIDATED)
            echo "deployment $id is VALIDATED; releasing it"
            release "$id"
            ;;
        *)
            echo "deployment $id: $state"
            ;;
    esac
    if [ $((SECONDS - started)) -ge "$wait_for" ]; then
        echo "deployment $id is still $state after $((SECONDS - started))s" >&2
        echo "check it with: VERSION=$version bash $0 --status $id" >&2
        echo "it may still be publishing; this is not a failed release" >&2
        exit 1
    fi
    sleep "$delay"
done
