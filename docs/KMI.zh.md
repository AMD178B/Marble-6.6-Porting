# Marble 6.6 厂商模块兼容基线 v1

本项目的局部 KMI 合同只覆盖 marble 6.6 现有驱动。它不等同于 Android GKI 认证，也不兼容 5.10。评估对象是更换内核后能否继续使用一整套旧模块。不要把不同构建的单个模块拼成一套。

## 基线与复测

基线为 Actions 50521425933 Rootless / Nova，诊断对照为 50819921419 Rootless。冻结文件按实际模块需求生成，未固定公钥、证书指纹或单个模块哈希。

- config/kernels/marble66-kmi.tsv 记录 3,427 个被模块引用的 vmlinux 导出项，含 CRC、导出类别和命名空间。
- config/kernels/marble66-module-exports.txt 记录 3,129 个由旧模块提供的符号，防止新内核与旧模块重复导出。
- 新增内核导入记录在 additional_kernel_imports。扩展冻结表需要独立审查，不允许按本次编译输出自动刷新。
- CI 在原有 CMS 验签后对每个变体单独运行本检查。冻结表覆盖内核接口与冲突，不能代替提供两套实际归档的双向验证。

在 Linux 使用 Python 3.11+、kmod、binutils、zstd 和 OpenSSL。只读取来自可信构建的完整解压归档，每个目录应含 Image、System.map、Module.symvers、.config、两个模块包、证书、DTBO 和 SHA256SUMS。

```sh
python3 -B ci/test_marble_kmi.py
python3 -B ci/marble_kmi.py /path/rootless /path/nova /path/diag --out cross.json
```

target 是候选内核，source 是保留的驱动集合，编号从 0 开始，按参数顺序。frozen 是历史符号基线。每套归档分别用原 Image 的证书核对自身模块，源码归档真实性仍依赖可信获取渠道。86 个早期模块与 441 个模块中的对应文件逐个核对。跨套时不要求证书相同。STATIC_MATCH 仅表示静态条件成立。当前保守要求完整 vermagic 及 DTBO 相同，变化时转人工审查。BLOCKED 或输入验证失败返回非零。

## 首轮结果

三个实际构建各有 441 个唯一模块，86 个早期副本，25,824 条版本化导入。每套签名核验、依赖 CRC 解析均通过。六个跨构建方向与三个同构建方向静态匹配，证书各不相同。三套对冻结表均通过。缺失导出、CRC、GPL 类别、命名空间、重复提供者、vermagic、DTBO 的负例均已验证。

签名来源与运行时许可分开判断。三套配置均启用 MODVERSIONS、MODULE_SIG、MODULE_SIG_PROTECT，未启用 MODULE_SIG_FORCE。固定内核源 828187e 的 kernel/module/{signing,main,gki_module}.c 区分未知密钥、损坏签名、受保护导出及导入。实测三套归档的 Image 与 System.map 中两个 GKI 查询函数分别表现为 protected_export 恒假、unprotected_symbol 恒真，符合该源码空表分支行为。config/kernels/abi_symbollist.raw 与实际导入集相差 16 个未列出的内核导入，不能直接当作已生效的运行时许可表。未改动这些策略。后续不同配置、ROM 或第三方内核需另查实际策略。

## 放行边界

报告中的 cross_load 保持 UNTESTED。未验证真实装载、设备树与硬件绑定、固件、启动参数、受保护接口运行时策略、私有结构体布局与行为语义。该检查也不评估分区 AVB 或 Recovery 的额外限制。不能据此自动发布单刷 boot 包。应在有原槽备份及可靠恢复路径的设备上逐方向另行验收，核对启动日志和模块拒载、存储、触控、显示、Wi-Fi、音频、充电、休眠唤醒及 Recovery。没有通过时继续使用同批配套镜像。
