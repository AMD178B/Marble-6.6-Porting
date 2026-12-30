#!/bin/bash
set -euo pipefail
umask 077
export GITHUB_WORKSPACE=$(cd "$(dirname "$0")/.." && pwd)
ci=$GITHUB_WORKSPACE/ci
ref=$(realpath "$1")
export RUNNER_TEMP=$(realpath -m "$2")
export VARIANT=rootless MARBLE_PROFILE=AOSP_ROOTLESS PYTHONDONTWRITEBYTECODE=1
export GITHUB_STEP_SUMMARY=$RUNNER_TEMP/summary.md
root=$RUNNER_TEMP/marble
export OUT_DIR=$root/out
if [[ $3 == init ]]; then
    mkdir "$RUNNER_TEMP"
    mkdir -p "$OUT_DIR"
    git clone -q --no-hardlinks --no-checkout "$ref/src" "$root/src"
    git -C "$root/src" checkout -q --detach ce481140b0b39e9e00bb13199d67176b62454702
    ln -s src "$root/sm8450"
    rsync -a --exclude=.git --exclude='*.ko' --exclude='*.cmd' --exclude='*.o' \
        --exclude='*.mod.c' --exclude='*.mod' --exclude=Module.symvers \
        --exclude=modules.order "$ref/modules/" "$root/modules/"
    python3 "$ci/aosp-replay.py" "$root/modules"
    cp "$ref/artifacts/.config" "$OUT_DIR/"
    cp "$ref/artifacts/dtbo.img" "$RUNNER_TEMP/verified-dtbo.img"
fi
cd "$root"
[[ $(git -C src rev-parse HEAD) == ce481140b0b39e9e00bb13199d67176b62454702 ]]
case "$3" in
init|kernel) python3 -u "$ci/marble-build.py" --kernel ;&
sign) python3 "$ci/marble-verify.py" --cert-only ;&
external) python3 -u "$ci/marble-build.py" --external ;&
verify) python3 "$ci/marble-verify.py" ;;
*) exit 2 ;;
esac
