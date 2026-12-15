#!/usr/bin/env bash
set -euo pipefail
: "${GITHUB_WORKSPACE:?}" "${RUNNER_TEMP:?}"
repo=$GITHUB_WORKSPACE
root=$RUNNER_TEMP/marble
mkdir -p "$root"
cd "$root"
lock() { jq -er --arg name "$1" --arg field "$2" '.sources[$name][$field]' "$repo/config/upstream-lock.json"; }
fetch_source() {
    local dir=$1 url rev
    url=$(lock "$2" url)
    rev=$(lock "$2" revision)
    git init -q "$dir"
    for delay in 2 8 16; do
        git -C "$dir" fetch -q --depth=1 --no-tags "$url" "$rev" && break
        sleep "$delay"
    done
    git -C "$dir" checkout -q --detach "$rev"
    test "$(git -C "$dir" rev-parse HEAD)" = "$rev"
}
fetch_source src kernel
fetch_source modules vendor_modules
ln -s src sm8450
git -C src apply --index "$repo/patches/kernel/stable-6.6.165.patch"
test "$(git -C src write-tree)" = "$(jq -r '.stable.merged_tree' "$repo/config/upstream-lock.json")"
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
case "$VARIANT" in
nova)
fetch_source src/Nova nova
git -C src/Nova apply "$repo/patches/nova/nova-maintenance-source.patch"
test -d src/drivers/kernelsu && test ! -L src/drivers/kernelsu
mv src/drivers/kernelsu "$root/unused-kernelsu"
ln -s ../Nova/kernel src/drivers/kernelsu
test src/drivers/kernelsu/Kbuild -ef src/Nova/kernel/Kbuild
if grep -Eq '^[^#]*susfs_extension\.o' src/Nova/kernel/Kbuild; then
    echo 'Unexpected SuSFS extension in Nova' >&2
    exit 1
fi
    ;;
rootless) ;;
*) exit 2 ;;
esac
cp "$repo/config/kernels/abi_symbollist.raw" src/
mkdir out
bash src/scripts/kconfig/merge_config.sh -m -O out "$repo/config/kernels/$VARIANT.config" \
    "$repo/config/kernels/marble66-thin.fragment"

url=$(lock clang url)
rev=$(lock clang revision)
tc=$(lock clang toolchain)
mkdir -p "llvm/$tc"
if curl -fLsS --retry 2 --connect-timeout 20 --max-time 420 \
    "$url/+archive/$rev/$tc.tar.gz" -o clang.tar.gz && tar -xzf clang.tar.gz -C "llvm/$tc"; then
    bin="$root/llvm/$tc/bin"
else
    git init -q prebuilt
    git -C prebuilt fetch --filter=blob:none --depth=1 --no-tags "$url" "$rev"
    git -C prebuilt remote add aosp "$url"
    git -C prebuilt config remote.aosp.promisor true
    git -C prebuilt config remote.aosp.partialclonefilter blob:none
    git -C prebuilt checkout "$rev" -- "$tc"
    bin="$root/prebuilt/$tc/bin"
fi
"$bin/clang" --version | tee clang-version.txt
grep -F 'r510928' clang-version.txt
for tool in ld.lld llvm-ar llvm-nm llvm-objcopy llvm-strip; do test -x "$bin/$tool"; done
echo "$bin" >> "$GITHUB_PATH"
