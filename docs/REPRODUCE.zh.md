# 离线复现 r31‑E 的修复

> **历史记录**　构建当前版本请看 [Marble 6.6.165 构建指南](BUILD.zh.md)。复查 r31‑E 时，请使用 [6.6.144 完整快照](https://github.com/AMD178B/Marble-6.6-Porting/tree/a2ba55566123c334ef423b2eafcc8ab38b9bbe7c) 中配套的文档、补丁和配置。下文保留了不同阶段的手工步骤，直接复制基础配置会漏掉当前版本的配置片段。

## 1. 固定源码和编译环境

在 WSL ext4 建立两份互相独立的工作树和输出目录。按 [锁定清单](../config/upstream-lock.json)取得内核、外置驱动、设备树和 Nova 的精确 Git 提交，选 Android Clang r510928（Clang 18）。确认 `git rev-parse HEAD` 与清单一致，生成两份 `Module.symvers`。若某个上游镜像不可用，请从能验证同一 Git 对象的来源取得源码。

以下 `AUDIT`、`KERNEL`、`MODULES`、`NOVA`、`CLANG_BIN`、`KBUILD_OUT` 和 `SIGN_PEM` 需设为实际绝对路径。签名 PEM 由复现者在库外生成，包含内核与模块共用的签名输入。`KBUILD_OUT` 每版单独建立，`variant` 使用 `rootless` 或 `nova`。

~~~sh
git -C "$KERNEL" apply --check "$AUDIT/patches/kernel/ufs-resume.patch"
git -C "$KERNEL" apply "$AUDIT/patches/kernel/ufs-resume.patch"

git -C "$KERNEL" apply --check --exclude='KernelSU/*' \
    "$AUDIT/patches/kernel/seccomp-detached-filter.patch"
git -C "$KERNEL" apply --exclude='KernelSU/*' \
    "$AUDIT/patches/kernel/seccomp-detached-filter.patch"

# Nova 版额外执行，先核对 Kbuild 连接指向 Nova/kernel
git -C "$NOVA" apply --check "$AUDIT/patches/nova/nova-builtin-new-maintenance.patch"
git -C "$NOVA" apply "$AUDIT/patches/nova/nova-builtin-new-maintenance.patch"
git -C "$KERNEL" apply "$AUDIT/patches/nova/susfs-6.6.165-marble.patch"
~~~

当前 Nova 变体的源码锁定在 [nova-lock.json](../config/nova-lock.json)（SukiSU-Nova `builtin-new`、susfs4ksu v2.4.0、KernelPatch 0.14.0）。`builtin-new` 是单编译单元布局，`drivers/kernelsu` 指向同一工作树里的 `Nova/kernel`，所以只断言 `drivers/kernelsu/Makefile -ef Nova/kernel/Makefile`，不再检查旧的 Kbuild 入口。历史 r31 的 `nova-maintenance-source.patch` 与 [upstream-lock.json](../config/upstream-lock.json) 的 Nova 条目保留给归档记录，不再用于构建。Nova 专用配置由 `config/kernels/nova-full.fragment` 在共享 thin fragment 之后合并。裸 GKI 以 `CONFIG_KSU` 关闭为准。实际渲染的 Android 运行配置保存在 [config/kernels](../config/kernels/)。按之前记录，两个独立冷编译样本与历史 Image 哈希不同、两份符号表均匹配历史归档。本页包含后续源修复的组合步骤，每次重新运行配置和编译验收。 [冷编译记录](../verification/kernel-cold-build.json)

~~~sh
mkdir -p "$KBUILD_OUT"
cp "$AUDIT/config/kernels/$variant.config" "$KBUILD_OUT/.config"
export PATH="$CLANG_BIN:$PATH" LC_ALL=C TZ=UTC
export KBUILD_BUILD_USER=build KBUILD_BUILD_HOST=marble KBUILD_BUILD_VERSION=3
export KBUILD_BUILD_TIMESTAMP='Thu Nov 19 12:00:00 UTC 2026'
export SOURCE_DATE_EPOCH=1795089600
export KCFLAGS="-ffile-prefix-map=$KERNEL=/src/kernel -ffile-prefix-map=$KBUILD_OUT=/build/kernel -fdebug-compilation-dir=/build/kernel"
export KAFLAGS="$KCFLAGS"

make -C "$KERNEL" O="$KBUILD_OUT" ARCH=arm64 LLVM=1 LLVM_IAS=1 LOCALVERSION= olddefconfig
cmp "$AUDIT/config/kernels/$variant.config" "$KBUILD_OUT/.config"
make -C "$KERNEL" O="$KBUILD_OUT" ARCH=arm64 LLVM=1 LLVM_IAS=1 LOCALVERSION= \
    CONFIG_MODULE_SIG_KEY="$SIGN_PEM" -j4 Image modules
sha256sum "$KBUILD_OUT/arch/arm64/boot/Image" "$KBUILD_OUT/Module.symvers"
~~~

## 2. 重建驱动

在锁定的驱动树上用 `git am` 集成 [Group E 两提交](../patches/drivers/0001-0002-group-e.mbox)。用 `git patch-id --stable` 核对补丁序列。调试用的 A–D patch 在 `history/patches/`，只用于追踪各次试验。

~~~sh
git -C "$MODULES" am "$AUDIT/patches/drivers/0001-0002-group-e.mbox"
git -C "$MODULES" apply --check "$AUDIT/patches/drivers/platform-waipio.patch"
git -C "$MODULES" apply "$AUDIT/patches/drivers/platform-waipio.patch"

SSG="$MODULES/qcom/opensource/securemsm-kernel"
make -C "$KERNEL" O="$KBUILD_OUT" ARCH=arm64 LLVM=1 LLVM_IAS=1 LOCALVERSION= \
    M="$SSG" KERNEL_SRC="$KERNEL" SSG_MODULE_ROOT="$SSG" \
    MARBLE_NATIVE_QSEECOM_LISTENER=y CONFIG_DISABLE_TEST_MODULES=y \
    CONFIG_CRYPTO_DEV_QCRYPTO=n CONFIG_HW_RANDOM_MSM_LEGACY=n modules

grep -w qseecom_process_listener_from_smcinvoke "$SSG/Module.symvers"
modinfo -F depends "$SSG/smcinvoke_dlkm.ko"
~~~

不同 Kbuild 布局下，可像历史构建将外置树作为内核树的兄弟目录，并使用该目录的相对 `M=`。如果旧 `trace_smcinvoke.h` 的 `TRACE_INCLUDE_PATH` 指向固定树，构建隔离副本前使它指向实际树，并使用可复现的路径映射。

- Group E 模块必须一起编译或让消费者以提供者的符号表参与 MODPOST。参考导出 CRC 是 `0x3eb297e8`。对每种内核分别核对模块签名、vermagic、105/109 个导入 CRC 和对应提供者。模块 strip 在签名前执行，通过内核 `scripts/sign-file` 按自身配置签名。重新生成完整 `modules.dep`，QSEECom 在 SMCInvoke 前可用。 [历史签名和依赖记录](../verification/r31-module-verification.json)
- 其余 Android 驱动按[历史 28 组构建次序](../config/platform-build-plan.json)及[模块放置](../config/module-layout-reference.json)重建。将命令内的 `<KERNEL_SRC>` 等占位替换为本机目录，`KBUILD_EXTRA_SYMBOLS` 由本次上游依赖编译生成。`platform-waipio.patch` 已含早期 Synx Kbuild 选择，单独的 Synx patch 用于审阅。相机加 `CONFIG_MSM_GLOBAL_SYNX=y`、`-DCONFIG_MSM_GLOBAL_SYNX=1`，包含 Synx v1 的 `msm/synx`、`include`、`include/uapi`、`include/uapi/synx`。音频单独以 `TARGET_PRODUCT=marble`、`MODNAME=audio_dlkm` 构建，核对 `CONFIG_TARGET_PRODUCT_MARBLE` 和双方放大器。 [平台源码差异](../verification/platform-source-diff.json)
- Android 显示采用 `patches/drivers/als/` 的 C/头文件及 hook，编译 `MARBLE_LEGACY_ALS=y`，设备节点为 `light_events`。Sixzone/CWB 在对应 `qcom/opensource/display-drivers` 上分别核对上下文。软依赖补丁前半从顶层应用到 `modules/`，末段依赖历史独立 pinctrl-waipio 构建输入。切勿将不匹配的 pinctrl 模块作为通用替代。
- DTB/DTBO 必须对应目标 ROM、模块及板级配置。锁定的设备树提交用于溯源，历史配套 DTB/DTBO 的哈希在 [reference-build.json](../config/reference-build.json)。还需 [准备本地 vendor 文件](VENDOR-INPUTS.zh.md)。触控、背光与 FastRPC 的自有用户态兼容层见[构建方法](USERSPACE-COMPAT.zh.md)。其中未取得可用源码或精确供应版本的改版用户态组件，是完整复现的外部依赖。

## Marble M16T 面板物理 DPI

OriginOS 7 Stage 89 沿用的 Qualcomm SDM 以 0.1 mm 为单位读取 `36_0d_0b` 面板的物理宽高。6.6 配套设备树的 `70 × 154` 使 SDM 报告 `3918.86 × 3958.44` DPI。把 Marble 板级节点改为原厂值 `695 × 1545` 后，Stage 89 实机的 DisplayManager 回到 `394.705 × 394.563` DPI。

如果目标 ROM 使用同样的 SDM 尺寸约定，在 [锁定的设备树源码树](../config/upstream-lock.json)应用 [板级补丁](../patches/device-trees/marble-m16t-stock-sdm-physical-size.patch)。裸 GKI 和 Nova 各使用与目标底包配对的修正版 DTBO。使用标准毫米语义的 HAL 保留原设备树值。其他面板按实测核对尺寸。

~~~sh
PATCH="$AUDIT/patches/device-trees/marble-m16t-stock-sdm-physical-size.patch"
git -C "$DEVICE_TREES" apply --check "$PATCH"
git -C "$DEVICE_TREES" apply "$PATCH"
~~~

重建 DTBO 后，按目标 ROM 的设备树表核对实际选中的条目和面板节点。Stage 89 的实测索引为 2，其他 ROM 的索引可能不同。用 `fdtget -t u` 确认两个属性分别为 `695` 和 `1545`，再重签 DTBO 并更新同一套 `vbmeta` 中的 DTBO 描述符。两版均核对完整 AVB 链、分区容量和回读哈希。启动后用 `adb shell dumpsys display` 核对实际 DPI，并重测图片查看器的缩放。

## 3. 离线组合和实机验收顺序

1. 从目标 ROM 只读导出 `vendor`、`vendor_boot`、`vendor_dlkm` 及启动和 AVB 链输入。对照 [历史布局](../config/module-layout-reference.json)选同 ABI 的模块集，保留 ROM 的目录、文件元数据与加载规则，避免混合 5.10/6.6 模块。按 [vendor 清单](../config/vendor-binary-inputs.json)查本地配套文件。
2. 将新模块和重算后的加载表装入离线 staging。`vendor_boot` 保留目标的 ramdisk 表和未改的启动配置，只去掉历史试验添加的 `kernel.log_buf_len` 和 `kernel.qseecom_dlkm.dyndbg`。重建 EROFS 时按原有布局保留属性。独立检查 LP 分区组余量、描述符、分区末端哈希树/FEC 范围和回读哈希。
3. 用相同规则给裸 GKI、Nova 各跑一遍。AVB 以目标实际受信的签名链、描述符和引导状态为依据。历史实测的 `flags=3` 与单独 `flags=0` 离线候选属于不同验收范围。旧 ZIP 差分和哈希只用来审计。
4. 真机按 [修复历史](FIX-HISTORY.zh.md)复验。先从冷启动日志确认 Listener 10 分发、`fidoca` 和 `gfmar`，本人用原凭据解锁并确认 `RUNNING_UNLOCKED` 与原资料可用。再用授权内容校验 MediaDrm L1、实际 `HW_SECURE_ALL` 会话、画面和多次拖动。逐项补测声音、相机、ALS、息屏唤醒及 NFC，记录测试底包和变体。

本项目的参考证据是来源身份、功能和实机观察。与历史 ZIP 逐字节相同还需要历史改版用户态、精确预编译环境及签名输入。当前文档将已有证据与尚需补齐的输入列在对应步骤。
