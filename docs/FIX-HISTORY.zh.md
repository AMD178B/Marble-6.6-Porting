# 修复过程

## 6.6.165

| 范围 | 修改与核对位置 |
| --- | --- |
| 内核与驱动 | [Linux 6.6.165 增量](../patches/kernel/stable-6.6.165.patch)和 [ThinLTO 配套](../patches/thinlto/)包含蓝牙管理队列锁、显示、触控等适配。 |
| 充电与指纹 | [关闭不支持的无线充电路径并恢复指纹事件](https://github.com/AMD178B/Marble-6.6-Porting/commit/747f77d6d26dbbe05d1ff7a5ab46411fe55abefb)，保留有线充电。 |
| 内存与带宽 | [共享配置](../config/kernels/marble66-thin.fragment)启用 MGLRU、ZRAM 回写与多级重压缩。[MI_DCVS_ARBI](../drivers/mihw/) 通过每核快照读取 memlat 数据。 |
| 冻结事件 | [Millet](../drivers/android/marble_millet.c) 上报 Binder、信号及网络事件。协议与 [ROM 属性](BUILD.zh.md#rom-配套)需配套。 |
| 网络服务 | [Minet](../net/marble_minet.c) 与 [MiWiLL](../net/marble_miwill.c) 提供原版 minetd 初始化所需的两组接口。 |
| Interconnect | [关闭可写 debugfs 测试客户端](../patches/kernel/icc-debugfs.patch)，保留实际带宽请求路径。 |

## 最初迁移和 r31 继承的修复

| 阶段 | 修复方法 | 核对依据 |
| --- | --- | --- |
| Android 6.6 启动 | 匹配 Marble 的 DTB/DTBO、启动 ramdisk、动态分区映射和早期驱动依赖，保留目标 Android 的加密及固件配置。 | [内核配置与锁定](../config/)及[板级构建次序](../config/platform-build-plan.json) |
| 声音 | 按 `TARGET_PRODUCT=marble` 重建 `machine_dlkm`，实际编译命令确认 `CONFIG_TARGET_PRODUCT_MARBLE`，保留双 AW882xx 和目标音频 HAL 配套。 | [平台源差异](../verification/platform-source-diff.json)及[复现方法](REPRODUCE.zh.md) |
| 相机 | `CONFIG_MSM_GLOBAL_SYNX=y`，使用 Synx v1 的头和 ABI。FastRPC 节点、用户态库及固件必须配套。测试前后摄 Camera2 PRIVATE/YUV 实际出帧、切换和拍照。 | [Synx 构建差分](../patches/drivers/synx-native-waipio-selection.patch) |
| 亮度、触控和传感器 | 独立暴露 `light_events`，为目标显示 HAL 保留正确接口，核对手动亮度、自动亮度、唤醒及闪烁。触控、传感器和红外配置随目标 ROM 匹配。 | [ALS 驱动源码](../patches/drivers/als/dsi_display_legacy_als.c)及[本地载荷](VENDOR-INPUTS.zh.md) |
| NFC | 将普通 NFC 标签读写与系统卡包安全元件会话分开测试。历史候选采用配套 QTEE connector 和兼容库，卡包识别实测通过。 | [载荷路径、基线与替换哈希](../config/vendor-binary-inputs.json) |
| seccomp | 释放已分离的 seccomp 过滤器，Nova 的调整独立应用。 | [公共补丁](../patches/kernel/seccomp-detached-filter.patch)及 [builtin-new 维护补丁](../patches/nova/nova-builtin-new-maintenance.patch) |
| 休眠与跨分区 EIO | 区分休眠未进入和唤醒后 I/O 失败。补足 UFS Qualcomm 恢复和 ICE 时钟／错误处理。尚无所有长期待机场景均通过的记录。 | [UFS／ICE 补丁](../patches/kernel/ufs-resume.patch) |
| 游戏小窗闪屏 | 结合有／无小窗场景检查 DRM 原子提交和无输出缓冲的空闲显示写回，保留 Sixzone 布局兼容及 CWB 修复。 | [Sixzone](../patches/drivers/sixzone-v17.patch) · [CWB](../patches/drivers/cwb-idle.patch) |
| IPA、视频与引脚模块 | 按实际提供者配置修正 MDT/SCM、ARM SMMU、MMRM 与虚拟 TLMM 依赖。 | [软依赖源码差分](../patches/drivers/softdep-source-revision.patch) |
| Android 安装集成 | 按原槽位和 DTB/DTBO 组合选底包配置。双语菜单由音量键选择内核、备份与确认。动态重建 Android 分区，校核容量、哈希与 AVB 等条件，写入后回读。 | [历史包差分](../verification/r31-package-delta.json)及[验收范围](#离线兼容范围) |

[CPU 亲和性诊断](../patches/kernel/affinity-einval-diagnostics.patch)单独编译验证，历史 r31 内核不含该诊断。

## Widevine 与解锁 A–E 试验链

首版同时更换 OEMCrypto 的配套依赖、添加私有 TA 加载库并调整 ACK。三项变更无法独立归因。后续恢复原厂 OEMCrypto、Mink、TA 加载库与 `ssgtzd`，用同一用户态比较。此前强制在第 128 次续跑退出的候选在首屏复位，安全侧会话未完成的证据随复位试验记录，后续候选撤掉强制上限。

| 组别 | 单独变化 | 观察结果 |
| --- | --- | --- |
| r30 控制 | 固定原厂用户态和旧驱动 | `fidoca` 6.961 s 成功、可解锁，CDM L3。 |
| A | 兼容旧 `SERVER_REQ` 4 字节布局 | `fidoca` 7.206 s、可解锁，后续旧 INVOKE/ACCEPT 报 ENOTTY，L3。 |
| B | A 基础上单独改原生 8 字节 ACK | `fidoca` 7.296 s、可解锁，L3；未保留此 ACK 改动。 |
| C | 补齐 INVOKE、ACCEPT、旧 ACK 的字段和参数槽转换 | 暖启动 `gfmar` 10.170 s 卡入 Listener 10，会话 129。GateKeeper 57.679 s 后 EBUSY。关机再开机于 10.298 s 复现，排除必须依赖旧的暖重启会话。 |
| D | 增加早期回调诊断点 | 6.489 s 捕获状态 1 的 Listener 10 请求进入返回 `-EOPNOTSUPP` 的占位路径；之后 `gfmar` 约 10.396 s 进入状态 2。 |
| E | 保留旧 ioctl 转换，让 QSEECom 提供实际 Listener 分发；qseecom_dlkm 先加载 | 关机再开机后 4.193 s 注册 Listener 10、9.525 s `gfmar` 加载成功，`RUNNING_UNLOCKED`，用户确认内部存储可读。MediaDrm L1 与 `HW_SECURE_ALL` 会话实测。 |

A–D 与单独的元数据诊断补丁保存在 [history/patches](../history/patches/)。正式 E 的 [两提交序列](../patches/drivers/0001-0002-group-e.mbox)恢复原生 QSEECom 的锁、队列、唤醒和续跑，未保留 D 的高频日志。4→16 字节 SERVER_REQ、24→32 字节 INVOKE、48↔56 字节 ACCEPT 和旧 ACK 入口保留原生 ABI。ACCEPT 的事务 ID、对象和指针分别从旧偏移 4/12/40 映射到 24/32/48，参数槽按缓冲或对象类型从 16↔24 字节双向转换。LOG 命令保持原生。没有证据表明改 DMA 同步方向或伪造回执能替代实际分发。

正式 r31 清理早期 bootconfig 中的 `kernel.log_buf_len` 与 `kernel.qseecom_dlkm.dyndbg` 诊断项。E 启动后另做有线补采，PIN 解锁 GateKeeper 6 次 2.115–23.757 ms，单独 KeyMint 硬件 AES 7 次 0.688–10.727 ms，返回均为 0。首次冷启动各笔 SCM 耗时缺失。授权测试视频 1920×856 SDR 累计播放 211.061 秒，3 次拖动、2 次前后台切换，0 播放器错误，肉眼无绿屏或花屏，临时安全缓冲最终回落为 0。参考 [SCM 逐笔数据](../verification/group-e-scm-timing.csv)和[驱动签名及依赖](../verification/r31-module-verification.json)。

## 离线兼容范围

- 官方 [OS3.0.5.0](../verification/os3-historical.json) 和 [OS2.0.215.0](../verification/os2-historical.json) 两版通过历史离线分区重建。历史报告读取到 r31 顶级 flags=3；另行实验的 flags=0 验证链有自己的输入预检和离线候选。
- [存档 HyperT](../verification/hypert-historical.json) 与[已装 Group E](../verification/installed-e-historical.json)覆盖测试通过，各记录的 AVB 与兼容范围应按该输入判断。
- 江南烟雨断桥殇 3FB35 的 DTB/DTBO 组合不在已知档案，另有 AVB 描述符范围和 LP 分组空间约束。瞄准其他移植包时独立验证这些条件及内核 ABI。
