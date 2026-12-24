# Marble 6.6.165 · QCA6490 恢复失败

## 范围和依据

检查的是 [冻结的模块源码](https://github.com/tgiraud2007/android_kernel_xiaomi_sm8450-modules-6.6/tree/65014260f19ab34922f2a3a2069a90fc0191bf95/qcom/opensource/wlan)，不是故障时的设备日志。仅凭隔夜后无法打开 Wi-Fi 不能确认触发原因、概率或锁环。这里修复可达的错误出口和状态失配。

对照 [LazyBonesLZY 的公开提交 241f76d](https://github.com/LazyBonesLZY/Marble-6.6-Porting/commit/241f76df2c40dae96b74fa3f9f15422b89beb360)。采用同类 PCIe 恢复和显式 ON 超时处理思路，按本分支状态机另行实现。不增加 ColorOS 专用可写复位或 HAL 查询节点。补丁随原驱动许可证分发，保留原文件版权声明。

## 处理路径

- platform/cnss2/pci.c 的系统 resume 在取得有效上下文后统一释放挂起标志和 DRV 记录。总线失败时保留错误，跳过主机 resume。只有系统唤醒时总线恢复失败，且链路已起来但 PCI 仍未使能或 MHI 仍挂起，才在解锁和清理挂起标志后复核状态，请求普通恢复。底层物理链路失败原有处理仍在。
- platform/cnss2/main.c 的普通恢复和链路自恢复共用上电处理。QCA6490 已有 PCI 链路训练重试。只在已注册、已探测、确认断电等条件成立时追加一次冷启动机会，等待沿用 POWER_ON_RETRY_DELAY_MS，延迟后再检查。缺少 MHI 控制器和策略拒绝不自动重试。不覆盖平台的故障断言策略。
- 终态错误清理恢复标志、解除恢复唤醒源、通知卸载等待者。已断电且仍具备重试条件时记录 retry_powerup。通过原有 PLD 自恢复入口请求再次上电时，在 CNSS 串行队列复核状态，不重复调用 HDD shutdown，也不把这次请求当作首次 FW 引导。异步上电成功仍要等固件和主机 reinit。
- qcacld-3.0 的 /dev/wlan 只在显式 ON 等待超时且 HDD 仍在恢复时请求 PCIe 自恢复。当前写操作仍返回原错误。WAIT_FOR_READY 和 OFF 不发起该请求。不强制清除 HDD 状态，不伪造启动完成。持续硬件故障、异步固件不响应、关闭恢复或断言触发仍可能需要重启。

## 验证与回退

通过 ci/marble-sources.sh 在两个构建变体共用的准备阶段应用。离线运行 python3 -B ci/check-wlan-recovery.py <模块仓库>。测试使用临时 Git 索引和临时对象目录，对照原有两个补丁、新补丁、关键源码出口及反向还原树。源码断言不验证并发时序或硬件恢复。

后续需在另行授权的构建中核对 cnss2.ko 和 qca_cld3_qca6490.ko 的签名、符号与实际装载位置。仅更新 boot 且保留旧模块不会生效。之后分别验证正常待机、PCI 使能失败、MHI 唤醒失败、首次及连续上电失败、并发 ON、恢复中卸载和正常重新连接。验收时核对唤醒源释放及成功 reinit 后的真实联网。回退时还原本地修复提交，当前无设备改动。

## 测速中断风险复查

公开提交 241f76d 与本地初版 759aa65 都在共享函数 cnss_pci_resume_bus 中增加了链路故障处理。该函数除系统唤醒外还服务于 cnss_auto_resume 和 cnss_pci_qmi_send_get。运行时唤醒可能源于内部请求、驱动回调或自动唤醒兜底。QMI 仅在已自动挂起且没有在途引用等条件下进入。持续大流量不一定满足这些条件。

cnss_pci_set_mhi_state 先检查状态位，也可能在尝试阻止 L1 时失败。此处返回非零不能单独证明 PCIe 已断。若误调 cnss_pci_link_down，平台可能发起 MSM_PCIE_HANDLE_LINKDOWN 或转入 cnss_pci_handle_linkdown，进一步通知固件下线并触发重连。修订后保留原版物理链路故障处理，移除共享路径新增的两处调用。未禁用运行时节能，未修改吞吐参数。

W1 阶段离线测试逐函数比对冻结基线的 suspend_bus、resume_bus、runtime_resume、auto_resume、qmi_send_get。普通系统唤醒错误请求在 bus_lock 外发起，并受芯片、注册、探测、固件状态、错误通知、恢复策略及电源状态约束。运行时回调兜底未接收 cnss_auto_resume 的返回值属于原有行为，本次未改，不能把返回成功作为总线恢复成功的证据。

现场排查需先确认运行中的模块版本。连续上下行、短突发间歇流量、系统睡眠再唤醒应分组记录。对齐最后一包、Runtime resume、Failed to set MHI state、PCI link down、FW_DOWN、reinit 和断开关联事件。ColorOS 分支另检查是否先出现 Triggering CNSS recovery via pci_reset。该节点需非零写入才触发，本地主线未添加。若断流前没有相应事件，需另查数据通路、AP 断联与漫游。无故障时序不能归因。

## RC3.1 源码候选

W1 基线为 cec3ee7。Nova 和 Rootless 共用以下四项 WLAN 修复。检查脚本先验证 W1，再逐层检查 W2 并逆序还原。修改沿用原文件许可证。

| 提交 | 修改 | 边界 |
| --- | --- | --- |
| 31a6054 | dp_rx_thread.c 按 vdev 清队补计 gso_segs，与正常出队一致 | 需要聚合包在清队时仍排队，纯 TCP 稳态不能直接归因 |
| d22c686 | QMI 总线恢复失败不递增使用计数，HDD 四处调用失败均跳过 put | PCI_LINK_UP 早于 PCI 使能及 MHI 完成，后续仍可能提前返回成功 |
| 84f55b2 | dp_tx_desc.h 在暂停更高优先级队列前复核对应停止线 | 默认比例下以 1000 个描述符举例，151→150→151→150 只应暂停 BE/BK，VI 停止线为 120 |
| b6659a4 | 超时 ON 走 PLD_REASON_RETRY_POWERUP，无失败标记时返回 -EAGAIN，避免迟到请求触发普通恢复 | 事件线程仍复核状态，实际并发时序待验证 |

最后一项在厂商模块间新增 cnss_retry_powerup 导出和引用。CONFIG_CNSS_OUT_OF_TREE 下必须配套使用同版 cnss2.ko 和 qca_cld3_qca6490.ko。禁止新主机驱动搭配旧平台模块。未改变内核 GKI 清单，符号版本、签名与加载兼容性未验证。未定义该配置时专用请求直接返回。

K4 独立提交 c85198c 仅改 Nova 维护补丁和摘要。锁定版本 5a3ec414 的 is_init 同步读凭据且不保留指针，借用 current_cred() 即可。与原维护补丁加单独 K4 的结果树一致。cred_jar 增长待实测。

各提交同时改动公共脚本，单项对照需保留对应的应用行与断言。全部回退可检出原始 cec3ee7。没有设备变更。
