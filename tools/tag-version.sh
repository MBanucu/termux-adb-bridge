#!/usr/bin/env bash
# Prints the Maven version for a release tag, or exits non-zero with a reason.
# A version on Central is permanent, so the tag has to be exactly vX.Y.Z (or
# X.Y.Z): a tag such as v1.2, v1.2.3-rc1 or v0.1.0-SNAPSHOT would otherwise
# publish a version Central refuses, or one no catalog mentions.
#
#   bash tools/tag-version.sh v0.1.0            # 0.1.0
#   bash tools/tag-version.sh refs/tags/v0.1.0  # 0.1.0 (a dispatched ref works too)
#
# The check is a case/grep pair rather than [[ =~ ]] so it behaves the same on
# macOS's bash 3.2, on Termux's, and in the workflow's ubuntu runner.
set -euo pipefail

ref=${1:-}
if [ -z "$ref" ]; then
    echo "usage: bash $0 <release tag, for example v0.1.0>" >&2
    exit 2
fi
# A release event gives the tag name; a dispatch can give the full ref.
tag=${ref##*/}
version=${tag#v}

if ! printf '%s' "$version" \
        | grep -Eq '^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$'; then
    echo "$ref is not a release tag such as v0.1.0: a version is bare" >&2
    echo "major.minor.patch (no suffix, no leading zero) and is permanent on" >&2
    echo "Maven Central" >&2
    exit 1
fi

printf '%s\n' "$version"
