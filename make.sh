#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
umask 077
export LC_ALL=C PYTHONDONTWRITEBYTECODE=1
cd "$(dirname "$0")"
export GITHUB_WORKSPACE=$PWD
[[ $PWD != *" "* ]] || { echo "Use a path without spaces" >&2; exit 1; }
for cmd in git make gcc g++ bc bison flex curl openssl python3 dtc lz4 zstd tar pahole \
    depmod modprobe modinfo readelf sha256sum; do
    command -v "$cmd" >/dev/null || { echo "Missing $cmd" >&2; exit 1; }
done
python3 -c 'import sys, cryptography; sys.exit(sys.version_info < (3, 11))'
rev=$(git rev-parse HEAD)
[[ -z $(git status --porcelain --untracked-files=normal) ]] || { echo "Commit local changes before building" >&2; exit 1; }
export RUNNER_TEMP="$PWD/out"
export GITHUB_STEP_SUMMARY="$RUNNER_TEMP/summary.md"
export OUT_DIR="$RUNNER_TEMP/marble/out"
mkdir "$RUNNER_TEMP"
mkdir "$RUNNER_TEMP/dist"
export INPUTS=$(realpath -m "${MARBLE_INPUTS:-$RUNNER_TEMP/inputs}")
mkdir -p "$INPUTS"
python3 -B -m unittest discover -s ci
python3 -B ci/marble-build.py --plan
python3 -B ci/inputs.py "$INPUTS"
python3 -B ci/dtbo.py "$(command -v dtc)" "$RUNNER_TEMP/verified-dtbo.img" "$INPUTS/dtbo.img"
bash ci/marble-sources.sh
root=$RUNNER_TEMP/marble
mkdir "$root/llvm"
tar -xzf "$INPUTS/clang.tar.gz" -C "$root/llvm"
export PATH="$root/llvm/bin:$PATH"
clang --version | tee "$root/clang-version.txt"
grep -F r510928 "$root/clang-version.txt"
for tool in clang ld.lld llvm-ar llvm-nm llvm-objcopy llvm-strip; do
    test -x "$root/llvm/bin/$tool"
done
ci=$GITHUB_WORKSPACE/ci
cd "$root"
python3 -B "$ci/aosp-replay.py" modules
python3 -Bu "$ci/marble-build.py" --kernel
python3 -B "$ci/marble-verify.py" --cert-only
python3 -Bu "$ci/marble-build.py" --external
python3 -B "$ci/marble-verify.py"
python3 -Bu "$ci/aosp-pack.py" "$root/artifacts" "$INPUTS" "$RUNNER_TEMP/dist" "$rev"
cd "$RUNNER_TEMP/dist"
sha256sum -c *.zip.sha256
