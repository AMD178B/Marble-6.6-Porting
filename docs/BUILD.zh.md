# 构建 Marble 6.6.165

本仓库保存设备改动、构建配置和上游版本。完整内核与外置驱动由 [marble-sources.sh](../ci/marble-sources.sh) 拉取。

## 在 GitHub Actions 构建

1. 打开 [Marble 6.6 165 ThinLTO](https://github.com/AMD178B/Marble-6.6-Porting/actions/workflows/build-marble-66.yml)，选择 **Run workflow**，分支选 `main`。
2. 分别查看 `kernel (rootless)` 和 `kernel (nova)`。两个任务使用独立的构建目录与签名密钥。
3. 在本次运行的 **Artifacts** 中选择 `marble66-165-rootless-<提交 SHA>` 或 `marble66-165-nova-<提交 SHA>`。工作流设置的保留期为 14 天。

[工作流](../.github/workflows/build-marble-66.yml)也会在推送 `marble66-165` 或 `marble66-millet-minet` 时运行。更新 `main` 不会重复触发全量编译。工作流中的磁盘清理只用于一次性托管环境，请勿在个人电脑上运行。

## 本地核对构建顺序

在仓库根目录运行以下命令。它们只检查脚本和外置驱动依赖顺序，不下载源码或编译内核。

```sh
bash -n ci/marble-sources.sh
python3 ci/marble-build.py --plan
```

计划应列出 28 组外置驱动。每行第二列是该组所需的前置符号表数量。完整构建按以下顺序进行。

| 环节 | 输入与检查 |
| --- | --- |
| 设备树 | [dtbo.py](../ci/dtbo.py) 下载固定版本的签名 DTBO，核对摘要和 AVB，使用 DTC 1.7.2 往返检查 9 个覆盖层，保留原镜像字节。 |
| 源码 | [upstream-lock.json](../config/upstream-lock.json) 固定内核、外置驱动与 Clang r510928。合入 stable 增量后核对 Git 树，再应用设备补丁。Nova 版本单独见 [nova-lock.json](../config/nova-lock.json)。 |
| 配置 | 从 [config/kernels](../config/kernels/) 读取对应版本的基础配置，合入 `marble66-thin.fragment`，Nova 再合入 `nova-full.fragment`。以 `olddefconfig` 后归档的 `.config` 为准。 |
| 编译 | [marble-build.py](../ci/marble-build.py) 先编译 Image 与树内模块，核对 Image 内嵌证书后再按 [依赖顺序](../config/platform-build-plan.json) 编译外置驱动。 |
| 签名 | [marble_sign.py](../ci/marble_sign.py) 先移除模块调试段，再使用本次构建的密钥签名。[marble-verify.py](../ci/marble-verify.py) 核对 CMS、模块名称、vermagic、显示与 WALT 符号。 |

## 检查下载的产物

每个版本单独解压到空目录。在含有 `SHA256SUMS` 的目录下，使用 GNU coreutils、GNU tar 和 zstd 执行以下命令。

```sh
set -eu
sha256sum --check --strict --quiet SHA256SUMS
tar --zstd -xf modules.tar.zst
tar --zstd -xf early.tar.zst
sha256sum --check --strict --quiet modules.sha256
test "$(find modules -type f -name '*.ko' | wc -l)" -eq 441
test "$(find early -type f -name '*.ko' | wc -l)" -eq 86
```

校验和用于检查下载和解压是否完整。每个模块的签名验证结果见 `verified-modules.tsv`。对照构建时保留 `.config`、`Module.symvers`、`System.map`、`certs/signing_key.x509` 及运行链接。重跑同一提交也可能产生不同的密钥。

| 文件 | 集成位置 |
| --- | --- |
| `Image` | 目标 ROM 的 boot 内核载荷，需配套该 ROM 的启动参数和 ramdisk。 |
| `modules.tar.zst` | 441 个模块，含 Wi-Fi 驱动。按 [模块布局](../config/module-layout-reference.json) 映射到 vendor_dlkm，并核对加载表。 |
| `early.tar.zst` | 从同一套 441 个模块中取出的 86 个早期模块，供 vendor_boot 使用。两个分区合计 527 个安装位置。 |
| `dtbo.img` | 经过核验的设备树覆盖镜像。需核对目标 ROM 的配套关系。 |

## ROM 配套

- Millet 使用传统 Netlink 协议 31，CESIUM 使用 30。核对 `product` 和 `mi_ext` 中的 `ro.millet.netlink` 以及系统最终生效值。只有客户端和内核都使用 31 时才按此方案配对。
- `minetd` 使用 Generic Netlink 的 `minet_genl`、`miwill_genl` 与对应的 `minet_event`、`miwill_event` 组。保留 ROM 原有服务，检查服务进程是否稳定并验证实际事件。真实双 Wi-Fi 冗余仍需双 STA 和兼容对端验证。
- ROM 需要自行处理启动镜像、模块依赖与加载顺序、文件上下文、分区容量和 AVB。默认工作流只提供集成产物。

## 双选卡刷包

沿用 GPU-r2-Wired-FP 原包。模板由维护者自行提供，不随源码分发。SHA-256 为 `9378ccaeacd7ab8063024b8beec0cc9fc149d63e4a6bbec63222f4e8b6fe755e`。在 Linux 解压同一轮 Actions 的两份内核产物，保留隐藏文件和 certs 目录，使用 Python 3.11 以上、kmod、zstd、OpenSSL 和 binutils。

```sh
python3 -B ci/makezip.py /path/to/GPU-r2-Wired-FP.zip rootless/ nova/
sha256sum Marble-6.6.165-Maintenance2.zip
```

若同仓已有名为 `marble-recovery-template`、仅含原 ZIP 的 Actions artifact，可在原手动工作流填入其运行编号 `template_run`。留空跳过打包。请解压下载的 artifact 后再核对内层 ZIP。勿混用不同批次的模块。

仅适用于原安装器支持的 marble / marblein 布局。音量上选 Rootless，下选 Nova，随后确认备份和写入。会同步更新 DTBO 和 [Skyward 0.6.1 OTA4](https://github.com/AMD178B/skyward/releases/tag/marble-v0.6.1-ota4)，部分布局还会更新 vendor 或扩容 vendor_dlkm。第三方 Root 可能失效。务必事先保留独立恢复手段，失败后留在 Recovery，使用原机原槽的 MarbleKernelBackups 恢复包。离线验证不能代替实机验收。
离线打包可指定 `--recovery recovery.img`。默认下载上述发布页的固定镜像并核对 SHA-256。该页同时提供 NTFS 组件对应源码。
