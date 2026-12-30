## Xiaomi marble 开发者集成候选

供 Redmi Note 12 Turbo / POCO F5 的 Android 15 GKI 6.6、4 KiB 设备树适配。尚未在目标 LineageOS 分支启动。包头哈希指维护仓库。内核快照 ce481140b0b39e9e00bb13199d67176b62454702，外置模块基于 65014260f19ab34922f2a3a2069a90fc0191bf95 加 Maintenance 2 补丁。Android Clang r510928 / LLVM 18，ThinLTO、CFI、BTF、SELinux、MODVERSIONS 和原模块签名机制保留。两个包同 uname，各有独立签名身份，整套选用。

- AOSP 关闭 MI_DCVS_ARBI，移除其 DDR 调整和对应 sysfs 控件，保留 Qualcomm memlat、DCVS、WALT、CPUFreq 和 Devfreq。检查 powerhint、init、vendor perf 配置是否写 dcvs_arbi。若依赖该节点，先用 Maintenance2 对照。对照保留原仲裁。
- 两者均不附带 Root、MAP、实验电池补丁或 FEAS 策略。保留 Millet 的 Binder、冻结通知及网络钩子，Minet 流量上报和 MiWiLL 虚拟接口。注册存在基础开销，Minet 有待报数据才安排工作，MiWiLL 打开需 owner 及底层网络。无需新增 PowerKeeper、Greeze 服务。未验证长期静默，暂不删接口。Android Binder、cgroup freezer、MGLRU、ZRAM 保留。
- 小米硬件接口保留。重点联调 msm_kgsl 与用户态 Adreno、msm_drm 与 SDE/DSI/背光、xiaomi_touch 与 goodix_ts、侧指纹与 TEE、camera 与 FastRPC、SSC 传感器、音频 ADSP、蓝牙、QCA6490/CNSS、RMNET、DWC3、充电和温控。启动、休眠、通话、认证、相机及功耗均待目标 ROM 验收。

## 接入

两版导出表差异仅为 AOSP 去掉 mi_dcvs_arbi_step 和 memlat_get_mi_cpu_stats。原 memlat.ko 需要前者，即使版本字符串相同也不能仅更换 Image。所有模块以本包为单位集成。

1. 开发参考为国行 Android 15 OS3.0.5.0.VMRCNXM。最低兼容版本未知。现有 HyperT vendor 已改加载流程，不能假设原厂 vendor 开箱可用。社区提取清单 OS3.0.4.0.VMRMIXM 另需核对。保留本机整套可回退的启动、模块、设备树与 vendor 输入。
2. 解压后用 sha256sum -c SHA256SUMS。使用裸 Image 或等价 Image.gz，沿用目标启动头、ramdisk、bootconfig 和 AVB 签名流程。dtb/dtb 为配套 vendor_boot 的原始 DTB 区，dtbo/dtbo.img 为基线配套覆盖表。先核对板号、面板、内存预留及固件，再决定复用。禁止直接将压缩包卡刷。
3. vendor_boot/lib/modules 放进首阶段 ramdisk 的 /lib/modules，按 modules.load 加载 86 项。vendor_dlkm/lib/modules 放到 /vendor_dlkm/lib/modules，含完整 441 项及相同的 86 项。保留索引、别名、softdep 和 blocklist。挂载后先按 modules.load.gki 预载通用模块，成功后再按 modules.load 加载其余列表。保留目标 init 就绪属性与失败处理，核对 /vendor/lib/modules 链接。该布局无独立 system_dlkm。若设备树强制拆分或 Recovery 需要额外模块，应重建索引、检查依赖和容量，勿混入 5.10 清单或另一包的 ko。
4. 替换设备树原有内核构建输入及各阶段模块列表，避免构建系统二次 strip 或重签。核对 ueventd、SELinux 标签、/dev/mi_display/light_events、TouchFeature、FastRPC heap、红外及 QSEECom 加载次序。保持 Enforcing，适配目标 Power HAL 和 Thermal HAL 的节点及单位。包内未提供专有 HAL、固件或 vendor 修改。Module.symvers 为内核构建输出，外置模块间 CRC 另从 ELF 实际导出核验。
5. 集成失败时恢复同一已知可启动 ROM 的完整配套输入并重新打包。两个开发包均不能代替原机备份。分发前按各组件许可提供对应源码并核对设备树再分发权限。

## 参考

- [社区设备树](https://github.com/lineage-marble-devs/android_device_xiaomi_marble/tree/lineage-24.0) 和 [官方公共配置](https://github.com/LineageOS/android_device_xiaomi_sm8450-common/blob/lineage-24.0/BoardConfigCommon.mk) 的 BoardConfig 为 Apache-2.0。社区 device.mk 采用 lineage-libperfmgr、Pixel Thermal 和小米指纹服务，其配置不能直接视作原厂 vendor。
- [社区内核](https://github.com/lineage-marble-devs/android_kernel_xiaomi_sm8450/tree/lineage-24.0) 为 5.10 系列，仅参考分阶段加载。[Android common](https://android.googlesource.com/kernel/common/+/refs/heads/android15-6.6/) 与 Linux 内核主体按 GPL-2.0，用户态接口例外及其他文件遵循各自 SPDX。
