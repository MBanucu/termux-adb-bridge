#!/usr/bin/env bash
# The tag-to-version rule, checked against the cases a release actually hits.
# No secrets, no network, no Gradle.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
script=$root/tools/tag-version.sh
failures=0

pass() { printf 'ok   %s\n' "$*"; }
fail() { printf 'FAIL %s\n' "$*" >&2; failures=$((failures + 1)); }

# accept <ref> <expected version>
accept() {
    local ref=$1 want=$2 got
    if got=$(bash "$script" "$ref" 2>&1); then
        if [ "$got" = "$want" ]; then
            pass "$ref -> $want"
        else
            fail "$ref gave '$got', expected $want"
        fi
    else
        fail "$ref was refused, expected $want (output: $got)"
    fi
}

# reject <ref> <why>
reject() {
    local ref=$1 why=$2 got
    if got=$(bash "$script" "$ref" 2>&1); then
        fail "$ref gave '$got', expected refusal ($why)"
    else
        pass "$ref refused ($why)"
    fi
}

accept v0.1.0 0.1.0
accept 0.1.0 0.1.0
accept refs/tags/v0.1.0 0.1.0
accept v10.20.30 10.20.30
accept v0.0.0 0.0.0
reject "" "no ref"
reject v1.2 "not three components"
reject 1.2 "not three components"
reject v1.2.3.4 "four components"
reject 1.2.3-rc1 "a suffix is not a release version"
reject v0.1.0-rc1 "a suffix is not a release version"
reject v0.1.0-SNAPSHOT "a snapshot is not a release version"
reject v01.2.3 "leading zero"
reject v1.02.3 "leading zero"
reject v1.2.03 "leading zero"
reject v "nothing after the prefix"
reject release-v1.2.3 "the tag is vX.Y.Z, not arbitrary text"

if [ "$failures" -ne 0 ]; then
    echo "$failures tag-version case(s) failed" >&2
    exit 1
fi
echo "all tag-version cases passed"
