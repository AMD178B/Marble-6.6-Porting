#!/usr/bin/env bash
set -euo pipefail
: "${GITHUB_WORKSPACE:?}" "${RUNNER_TEMP:?}"
repo=$GITHUB_WORKSPACE
root=$RUNNER_TEMP/marble
mkdir -p "$root"
cd "$root"
lock() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["sources"][sys.argv[2]][sys.argv[3]])' "$repo/config/upstream-lock.json" "$1" "$2"; }
fetch_pinned() {
    local dir=$1 url=$2 rev=$3
    git init -q "$dir"
    for delay in 2 8 16; do
        git -C "$dir" fetch -q --depth=1 --no-tags "$url" "$rev" && break
        sleep "$delay"
    done
    git -C "$dir" checkout -q --detach "$rev"
    test "$(git -C "$dir" rev-parse HEAD)" = "$rev"
}
fetch_source() {
    local url
    url=$(lock "$2" url)
    if [[ -n ${INPUTS:-} ]]; then url="$INPUTS/$2"; fi
    fetch_pinned "$1" "$url" "$(lock "$2" revision)"
}
fetch_source src kernel
fetch_source modules vendor_modules
ln -s src sm8450
git -C src apply --index "$repo/patches/kernel/stable-6.6.165.patch"
test "$(git -C src write-tree)" = "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["stable"]["merged_tree"])' "$repo/config/upstream-lock.json")"
grep -qx 'SUBLEVEL = 165' src/Makefile
git -C src apply "$repo/patches/kernel/ufs-resume.patch"
git -C src apply --exclude='KernelSU/*' "$repo/patches/kernel/seccomp-detached-filter.patch"
git -C src apply "$repo/patches/thinlto/kernel.patch"
git -C src apply "$repo/patches/thinlto/mihw-memlat.patch"
test ! -e src/drivers/mihw
test ! -e src/include/linux/mihw_memlat.h
cp -R "$repo/drivers/mihw" src/drivers/
cp "$repo/include/linux/mihw_memlat.h" src/include/linux/
sha256sum --quiet -c "$repo/config/mihw-sources.sha256"
git -C modules apply "$repo/patches/drivers/0001-0002-group-e.mbox"
git -C modules apply "$repo/patches/thinlto/drivers.patch"
sha256sum --quiet -c "$repo/config/thinlto-sources.sha256"
git -C modules apply "$repo/patches/drivers/marble-wlan-recovery.patch"
git -C modules apply "$repo/patches/drivers/marble-wlan-rx-flush.patch"
git -C modules apply "$repo/patches/drivers/marble-wlan-qmi-vote.patch"
git -C modules apply "$repo/patches/drivers/marble-wlan-tx-ac-threshold.patch"
git -C modules apply "$repo/patches/drivers/marble-wlan-on-retry.patch"
# Each module fix is independently removable. Run after the base stack.
for fix in "$repo"/patches/stability/modules/*.patch; do
    if [ -f "$fix" ]; then git -C modules apply --whitespace=error-all "$fix"; fi
done
git -C src apply "$repo/patches/kernel/marble-fp.patch"
cp "$repo/drivers/input/fingerprint/xiaomi_fingerprint.c" src/drivers/input/fingerprint/
git -C src apply "$repo/patches/kernel/marble-millet.patch"
cp "$repo/drivers/android/"{marble_millet.c,millet_wire.h} src/drivers/android/
git -C src apply "$repo/patches/kernel/icc-debugfs.patch"
git -C src apply "$repo/patches/kernel/marble-minet.patch"
cp "$repo/net/"{marble_flow.h,marble_minet.c,marble_miwill.c} src/net/
cp "$repo/config/kernels/abi_symbollist.raw" src/
chmod 644 src/abi_symbollist.raw src/drivers/android/{marble_millet.c,millet_wire.h} \
    src/drivers/input/fingerprint/xiaomi_fingerprint.c src/include/linux/mihw_memlat.h \
    src/net/{marble_flow.h,marble_minet.c,marble_miwill.c}
find src/drivers/mihw -type f -exec chmod 644 {} +
python3 -B "$repo/ci/rootless_release.py"
mkdir out
bash src/scripts/kconfig/merge_config.sh -m -O out "$repo/config/kernels/rootless.config" "$repo/config/kernels/marble66-thin.fragment"
