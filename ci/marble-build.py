"""Build a hosted variant or an isolated local AOSP candidate."""
import json
import os
from pathlib import Path
import subprocess
import sys

repo = Path(__file__).resolve().parents[1]
config = repo / "config"
plan = json.loads((config / "platform-build-plan.json").read_text())["historical_build_order"]


def options(step, src, modules):
    root = modules / step["path"]
    opts = {}
    for arg in step["command"]:
        key, sep, value = arg.partition("=")
        if not sep or key in {"O", "M", "KERNEL_SRC", "ARCH", "LLVM", "LLVM_IAS"}:
            continue
        opts[key] = value.replace("<KERNEL_SRC>", str(src)).replace("<MODULES_SRC>", str(modules))
    opts.update(M=os.path.relpath(root, src), KERNEL_SRC=str(src))
    if root.name == "securemsm-kernel":
        opts.update(MARBLE_NATIVE_QSEECOM_LISTENER="y")
    elif root.name == "display-drivers":
        opts.update(DISPLAY_ROOT=str(root), MARBLE_LEGACY_ALS="y", CONFIG_DRM_MSM="m")
    elif root.name == "audio-kernel":
        opts.update(AUDIO_ROOT=str(root), MODNAME="audio_dlkm", TARGET_PRODUCT="marble",
                    KCFLAGS="-I" + str(root.parent / "mm-drivers/msm_ext_display/include"))
    elif root.name == "camera-kernel":
        synx = root.parent / "synx-kernel-v1"
        inc = " ".join("-I" + str(synx / p) for p in ("msm/synx", "include", "include/uapi", "include/uapi/synx"))
        opts.update(CONFIG_MSM_GLOBAL_SYNX="y", KCFLAGS="-DCONFIG_MSM_GLOBAL_SYNX=1 " + inc)
    return opts


def sequence(root):
    if len(plan) != 28:
        raise ValueError("unexpected external driver count")
    src, modules = root / "src", root / "modules"
    available = set()
    for step in plan:
        folder = modules / step["path"]
        opts = options(step, src, modules)
        deps = set(map(Path, opts["KBUILD_EXTRA_SYMBOLS"].split()))
        if not deps <= available or any("<" in v for v in opts.values()):
            raise ValueError((folder, deps - available, opts))
        yield folder, opts, deps
        available.add(folder / "Module.symvers")


def selected_profile():
    variant = os.environ["VARIANT"]
    profile = os.getenv("MARBLE_PROFILE", "HYPERT_" + variant.upper())
    variants = {"HYPERT_ROOTLESS": "rootless", "HYPERT_NOVA": "nova",
                "AOSP_ROOTLESS": "rootless"}
    if variants.get(profile) != variant:
        raise ValueError("Inconsistent build profile")
    return profile


def build(stage):
    aosp = selected_profile() == "AOSP_ROOTLESS"
    if not aosp and os.getenv("GITHUB_ACTIONS") != "true":
        raise SystemExit("Use the hosted workflow")
    root = Path(os.environ["RUNNER_TEMP"]) / "marble"
    out = root / "out"
    base = ["make", "-C", str(root / "src"), f"O={out}", "ARCH=arm64", "LLVM=1",
            "LLVM_IAS=1", "LOCALVERSION=", "CC=ccache clang", "LD=ld.lld",
            "-j" + str(min(14 if aosp else 6, len(os.sched_getaffinity(0))))]
    if aosp:
        base[base.index("CC=ccache clang")] = "CC=clang"
        if stage != "--external":
            subprocess.run([root / "src/scripts/config", "--file", out / ".config",
                            "--disable", "MI_DCVS_ARBI"], check=True)
        elif "# CONFIG_MI_DCVS_ARBI is not set" not in (out / ".config").read_text().splitlines():
            raise ValueError("Wrong output tree for AOSP")
    nova = os.environ["VARIANT"] == "nova"
    if nova:
        lock = json.loads((config / "nova-lock.json").read_text())["nova"]
        base.extend([f"RELEASE_COMMITS={lock['release_commits']}",
                     f"KSU_RELEASE_VER={lock['release_version']}",
                     f"KSU_BUILD_REF={lock['branch']}"])
    else:
        from rootless_release import configure, configured_release
        configure(root)
    if stage != "--external":
        subprocess.run(base + ["olddefconfig"], check=True)
    if not nova:
        base[base.index("LOCALVERSION=")] += configured_release(root)
    if stage == "--external":
        if not (out / ".marble-signer").is_file():
            raise ValueError("Missing Image certificate precheck")
        return external(root, base)
    actual = set((out / ".config").read_text().splitlines())
    required = {"CONFIG_LTO_CLANG_THIN=y", "CONFIG_LTO_CLANG=y", "CONFIG_CFI_CLANG=y",
                "# CONFIG_MI_DCVS_ARBI is not set" if aosp else "CONFIG_MI_DCVS_ARBI=y",
                "CONFIG_QCOM_MEMLAT=m",
                "CONFIG_QCOM_DCVS=m", "CONFIG_QCOM_PMU_LIB=m",
                "CONFIG_TOUCHSCREEN_XIAOMI_TOUCHFEATURE=m", "CONFIG_SCHED_WALT=m",
                "# CONFIG_LTO_NONE is not set", "CONFIG_KSU=y" if nova else "# CONFIG_KSU is not set",
                "CONFIG_LRU_GEN=y", "CONFIG_LRU_GEN_ENABLED=y", "CONFIG_ARM64_HW_AFDBM=y",
                "CONFIG_ZRAM=m", "CONFIG_ZRAM_DEF_COMP_LZ4=y", 'CONFIG_ZRAM_DEF_COMP="lz4"',
                "CONFIG_ZRAM_WRITEBACK=y", "CONFIG_ZRAM_MEMORY_TRACKING=y",
                "CONFIG_ZRAM_TRACK_ENTRY_ACTIME=y", "CONFIG_ZRAM_MULTI_COMP=y",
                "CONFIG_CRYPTO_LZ4=y", "CONFIG_CRYPTO_LZ4HC=y", "CONFIG_CRYPTO_ZSTD=y",
                "CONFIG_MODULE_SIG=y", "CONFIG_MODULE_SIG_ALL=y", "CONFIG_MODULE_SIG_SHA256=y",
                'CONFIG_MODULE_SIG_HASH="sha256"', 'CONFIG_MODULE_SIG_KEY="certs/signing_key.pem"'}
    required.update({"CONFIG_FINGERPRINT_XIAOMI_FP=y", "# CONFIG_MI_WIRELESS is not set"})
    required.add("CONFIG_MARBLE_MILLET=y")
    required.update({"CONFIG_NETFILTER=y", "CONFIG_IPV6=y", "CONFIG_NETDEVICES=y",
                     "CONFIG_NF_SOCKET_IPV4=y", "CONFIG_NF_SOCKET_IPV6=y"})
    if required - actual:
        raise ValueError(sorted(required - actual))
    if nova:
        required_nova = {"CONFIG_KSU_SUSFS=y", "CONFIG_KPM=y", "CONFIG_KSU_MANUAL_HOOK=y",
                         "CONFIG_KSU_SUSFS_INLINE_HOOK=y", "CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS=y",
                         "CONFIG_KSU_LSM_SECURITY_HOOKS=y",
                         "CONFIG_KALLSYMS=y", "CONFIG_KALLSYMS_ALL=y"}
        if required_nova - actual:
            raise ValueError(sorted(required_nova - actual))
        # Both alternatives depend on !KSU_SUSFS, so kconfig drops them from
        # .config entirely once SUSFS is on. Assert absence, not "# ... is not set".
        for line in actual:
            if line.startswith(("CONFIG_KSU_HACK_ARM64_BRANCH_LINK", "CONFIG_KSU_TAMPER_SYSCALL_TABLE")):
                raise ValueError(f"SUSFS-incompatible hook selected: {line}")
        susfs_off = {"# CONFIG_KSU_SUSFS_INLINE_HOOK is not set",
                     "# CONFIG_KSU_SUSFS_SUS_PATH is not set",
                     "# CONFIG_KSU_SUSFS_SUS_MOUNT is not set",
                     "# CONFIG_KSU_SUSFS_SUS_KSTAT is not set",
                     "# CONFIG_KSU_SUSFS_SPOOF_UNAME is not set",
                     "# CONFIG_KSU_SUSFS_ENABLE_LOG is not set",
                     "# CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS is not set",
                     "# CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG is not set",
                     "# CONFIG_KSU_SUSFS_OPEN_REDIRECT is not set",
                     "# CONFIG_KSU_SUSFS_SUS_MAP is not set",
                     "# CONFIG_KSU_SUSFS_PRIORITY_UID_FILTER is not set"}
        if susfs_off & actual:
            raise ValueError(sorted(susfs_off & actual))
    for line in actual:
        if (not nova and line.startswith(("CONFIG_KSU", "CONFIG_KERNELSU", "CONFIG_KPM"))) or (
                not nova and line.startswith("CONFIG_") and "SUSFS" in line) or line.startswith(
                "CONFIG_ARCH_HAS_NONLEAF_PMD_YOUNG="):
            raise ValueError(f"Unexpected root or MGLRU setting: {line}")
    if "CONFIG_QCOM_HYP_CORE_CTL=y" not in actual:
        print("::warning::Haven hyp_core_ctl unavailable on this tree. WALT core_ctl only.", flush=True)
    subprocess.run(base + ["Image", "modules"], check=True)
    # The built-in policy must never depend on the modular sampling driver.
    exports = {row[1]: row[2:4] for row in
               (line.split() for line in (out / "Module.symvers").read_text().splitlines())
               if len(row) >= 4}
    for name, owner in (("memlat_get_mi_cpu_stats", "drivers/soc/qcom/dcvs/memlat"),
                        ("mi_dcvs_arbi_step", "vmlinux")):
        if aosp and name in exports:
            raise ValueError(f"Unexpected MI export: {name}")
        if not aosp and exports.get(name) != [owner, "EXPORT_SYMBOL_GPL"]:
            raise ValueError(f"{name}: unexpected provider {exports.get(name)}")
    memlat = out / "drivers/soc/qcom/dcvs/memlat.ko"
    imports = subprocess.check_output(["llvm-nm", "-u", memlat], text=True).split()
    if ("mi_dcvs_arbi_step" in imports) == aosp:
        raise ValueError("memlat.ko does not match the selected DDR policy")
    # Goodix is built out of tree. modpost cannot infer this user during the
    # in-tree TRIM_UNUSED_KSYMS pass, so also keep the export in the whitelist.
    if not any(line.split()[1:2] == ["xiaomi_touch_notify_double_tap"]
               for line in (out / "Module.symvers").read_text().splitlines()):
        raise ValueError("xiaomi_touch.ko missing DT2W export")


def external(root, base):
    for folder, opts, deps in sequence(root):
        print(f"::group::{folder.name}", flush=True)
        for dep in deps:
            if not dep.is_file():
                raise FileNotFoundError(dep)
        env = None
        if folder.name == "qcacld-3.0" and os.environ["VARIANT"] == "nova":
            # WLAN diagnostics use __FILE__ from absolute vendor headers.
            flags = os.environ.get("KCPPFLAGS", "")
            env = dict(os.environ, KCPPFLAGS=f"{flags} -fmacro-prefix-map={root}=.".strip())
        subprocess.run(base + [f"{k}={v}" for k, v in opts.items()] + ["modules"], check=True, env=env)
        print("::endgroup::", flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--plan"]:
        for directory, _, deps in sequence(Path("/build")):
            print(directory.name, len(deps))
    elif sys.argv[1:] in (["--kernel"], ["--external"]):
        build(sys.argv[1])
    else:
        raise SystemExit("choose --plan, --kernel or --external")
