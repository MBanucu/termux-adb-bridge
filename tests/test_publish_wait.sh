#!/usr/bin/env bash
# Drives tools/central-publish.sh --publish and --wait without the portal: a
# stub `curl` answers the deployments list and records the release POST. The
# contract matters because a fresh upload is still VALIDATING when --publish
# starts, and posting then is a 400 (blackview-autostart saw that on 0.1.1).
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/termux-adb-bridge-publish.XXXXXX")
trap 'rm -rf "$work"' EXIT

mkdir -p "$work/bin"
cat >"$work/bin/curl" <<'STUB'
#!/usr/bin/env bash
# The script only reads the deployments list (GET) and posts the release (POST).
case " $* " in
    *" -X POST "*)
        echo post >>"$STUB_DIR/calls"
        exit 0
        ;;
esac
n=$(( $(cat "$STUB_DIR/n" 2>/dev/null || echo 0) + 1 ))
printf '%s\n' "$n" >"$STUB_DIR/n"
state=$(sed -n "${n}p" "$STUB_DIR/states")
[ -n "$state" ] || state=$(tail -n 1 "$STUB_DIR/states")
printf '[{"deploymentId":"%s","deploymentName":"termux-adb-bridge-1.0.0","deploymentState":"%s"}]\n' \
    "$STUB_DEPLOYMENT" "$state"
STUB
chmod +x "$work/bin/curl"

export PATH="$work/bin:$PATH"
export STUB_DIR="$work"
export STUB_DEPLOYMENT="00000000-0000-0000-0000-000000000001"
export CENTRAL_USERNAME=test CENTRAL_PASSWORD=test
export VERSION=1.0.0
export WAIT_INTERVAL=0

run_case() { # action, name, expected-status, expect-post, states...
    local action=$1 name=$2 expected=$3 expect_post=$4
    shift 4
    rm -f "$work/n" "$work/calls"
    printf '%s\n' "$@" >"$work/states"
    set +e
    VALIDATE_TIMEOUT=${VALIDATE_TIMEOUT:-10} \
    WAIT_TIMEOUT=${WAIT_TIMEOUT:-10} \
        bash "$root/tools/central-publish.sh" "$action" "$STUB_DEPLOYMENT" \
        >"$work/$name.out" 2>&1
    local status=$?
    set -e
    if [ "$status" -ne "$expected" ]; then
        echo "FAIL $name: exit $status, expected $expected" >&2
        cat "$work/$name.out" >&2
        exit 1
    fi
    local posted=no
    [ -s "$work/calls" ] && posted=yes
    if [ "$posted" != "$expect_post" ]; then
        echo "FAIL $name: POST=$posted, expected $expect_post" >&2
        cat "$work/$name.out" >&2
        exit 1
    fi
    echo "ok   $name (exit $status, POST=$posted)"
}

# --publish: the upload is still validating when the release job starts.
run_case --publish validating-then-validated 0 yes VALIDATING VALIDATING VALIDATED
# A deployment that is already out is not posted a second time.
run_case --publish already-published 0 no PUBLISHED
run_case --publish already-publishing 0 no PUBLISHING
# A failed validation must not be released, and must say so.
run_case --publish failed-validation 1 no FAILED
# A portal that never validates ends with the status hint, not a 400.
VALIDATE_TIMEOUT=0 run_case --publish never-validates 1 no VALIDATING

# --wait: release a VALIDATED deployment and poll until PUBLISHED.
run_case --wait validated-then-published 0 yes VALIDATED PUBLISHED
run_case --wait publishing-then-published 0 no PUBLISHING PUBLISHING PUBLISHED
run_case --wait failed-deployment 1 no FAILED
WAIT_TIMEOUT=0 run_case --wait never-publishes 1 no PUBLISHING

echo "publish-wait tests passed"
