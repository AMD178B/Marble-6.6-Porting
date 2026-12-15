# 许可、来源与鸣谢

## 项目文档与验证资料

本仓库由 **ZeroArch** 授权发布的原创说明与验证资料采用 **Creative Commons Attribution 4.0 International（CC BY 4.0）**。适用范围为 `README.md`、`NOTICE.md`、`docs/` 中的原创说明，`verification/` 中整理的测试记录与摘要，以及 `config/` 中的原创清单编排。复用时请署名 ZeroArch、附上许可链接并注明修改。[官方许可原文](LICENSES/CC-BY-4.0.txt) · [Creative Commons](https://creativecommons.org/licenses/by/4.0/)

## 用户态兼容层

`userspace/` 下的三个兼容层、符号导出表及构建脚本采用 [MIT 许可](LICENSES/MIT.txt)。请以该目录文件的 SPDX 标识为准。链接用的厂商组件由使用者提供，其许可按各自条款处理。

## 内核与驱动

- `patches/kernel/` 及 Linux 衍生补丁按目标文件的上游许可分发，包括适用的 Linux 系统调用例外。[Linux COPYING](LICENSES/Linux-COPYING.txt) · [GPL v2 原文](LICENSES/GPL-2.0.txt) · [Linux 系统调用例外](LICENSES/Linux-syscall-note.txt)
- `patches/drivers/` 与 `history/patches/` 中的内核驱动改动以锁定版本的目标文件为准。新 ALS 实现与 Sixzone 头文件标明 `GPL-2.0-only`。WLAN `ath_procfs.c` 适用原文件的宽松许可，原声明单独保留。Group E 保留作者、提交标识与 `Signed-off-by`。Waipio 触控补丁保留原版权和 SPDX 头，其触控配置值与历史版一致。[WLAN 许可与版权](LICENSES/ath_procfs-notice.txt) · [模块上游声明](LICENSES/upstream-notices/) · [Group E](patches/drivers/0001-0002-group-e.mbox)
- `patches/nova/` 的目标属于锁定版本的 Nova `kernel/`，按其 `GPL-2.0-only` 许可。`config/kernels/` 下的内核构建配置随所对应的 Linux／Nova 源码许可使用。当前 Nova 变体使用 [nova-lock.json](config/nova-lock.json) 中的 SukiSU-Nova `builtin-new` 提交；`susfs-6.6.165-marble.patch` 来自 [susfs4ksu](https://gitlab.com/simonpunk/susfs4ksu) `gki-android15-6.6`（SUSFS v2.4.0），`marble-kpm.py` 使用 [SukiSU KernelPatch](https://github.com/SukiSU-Nova/SukiSU_KernelPatch_patch) 0.14.0。[Nova 锁定版本许可](https://github.com/SukiSU-Nova/SukiSU-Nova/blob/5a3ec4145059ed2c4f22c70a16a28a616e104c33/docs/README.md#license)
- `patches/device-trees/` 按目标设备树上游文件的许可分发。补丁保留原文件和上游声明，来源见 [设备树版本锁定](config/upstream-lock.json)。
- 使用 [上游锁定清单](config/upstream-lock.json) 找到对应源码和逐文件声明。上游版权、许可文本和第三方材料按各自条款使用。

厂商载荷由使用者从自己有权使用的 ROM 或供方取得。文件路径和 SHA-256 用于确认来源与身份。项目发行范围见[本地二进制输入](docs/VENDOR-INPUTS.zh.md)。

## 鸣谢

- **ZeroArch** 负责 Marble 内核、设备驱动的适配、集成和实机验证。感谢提供故障复现与实测反馈的测试者。
- 感谢 Linux 内核社区、AOSP、tgiraud2007 及 SM8450 社区移植贡献者。感谢 Qualcomm Innovation Center、The Linux Foundation、The LineageOS Project 及相关源文件所列的作者。
- 感谢 SukiSU Nova、KernelSU 项目和贡献者，以及 PixelOS 社区提供的早期移植参考。感谢 AnyKernel3、AOSP AVB 和其他历史构建工具的作者。
