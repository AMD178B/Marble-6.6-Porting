# 本地构建

在 WSL 的 Linux 文件系统内构建。当前工作目录为独立 aosp/marble-6.6 工作树。准备与 Maintenance 2 相同的 clang r510928、pahole、kmod、rsync、lz4、zstd 及 OpenSSL。REF 指向已校验的 Maintenance 2 Rootless 构建根，含独立 src Git 快照、已应用维护补丁的 modules 源码和 artifacts。BUILD 指向尚不存在的独立绝对目录。每次 init 生成本批专用签名材料，禁止分发构建目录。

```sh
bash ci/aosp-local.sh "$REF" "$BUILD" init
python3 -B -m unittest discover -s ci
```

VARIANT 继续沿用 rootless / nova，缺省选择 HYPERT_ROOTLESS / HYPERT_NOVA。独立入口显式选择 AOSP_ROOTLESS。只读复用原配置和 DTBO，独立生成 OUT_DIR。不得将任一已有 HyperT 构建目录用作 BUILD。

CONTROL 指向 R16 Candidates/rootless，需保留原有上级 pack/checks/rootless/vendor_dlkm.json。INDEX 指向 R19 files/kernel66/vendor_dlkm/lib/modules，仅使用经 R16 摘要核实的加载清单和索引。DEST 是空的本地交付目录。REV 为维护分支提交。构建机与 Windows Git 分离时传入对应 Windows 工作树的提交。

```sh
python3 -B ci/aosp-pack.py "$CONTROL/artifacts" "$CONTROL" "$INDEX" "$DEST" 06c3e644d070cdd75693e09eda6827f34f4e2efc
python3 -B ci/aosp-pack.py "$BUILD/marble/artifacts" "$CONTROL" "$INDEX" "$DEST" "$REV" --aosp
```

交付检查采用内嵌证书、签名内容、实际导出 CRC、depmod、首阶段与全量模块逐字节对照、ZIP 回读。配套 DTB 取自已知哈希的 vendor_boot，仅作硬件输入。
