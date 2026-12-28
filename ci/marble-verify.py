"""Check the actual arm64 Image banner and all in-tree and external modules."""
from pathlib import Path
from hashlib import sha256
import json
import os
import shutil
import subprocess

import sys
from marble_sign import check_signer, sign_all

repo = Path(__file__).resolve().parents[1]
root = Path(os.environ["RUNNER_TEMP"]) / "marble"
out = root / "out"
dest = root / "artifacts"
release = (out / "include/config/kernel.release").read_text().strip()
expected = json.loads((repo / "config/upstream-lock.json").read_text())["kernel_release"]
if os.environ["VARIANT"] == "rootless":
    from rootless_release import configured_release
    expected = expected.split("-", 1)[0] + configured_release(root)
image = out / "arch/arm64/boot/Image"
if release != expected or f"Linux version {release} ".encode() not in image.read_bytes():
    raise ValueError(f"Image banner / kernel.release mismatch: {release}, expected {expected}")
if "CONFIG_FINGERPRINT_XIAOMI_FP=y" not in (out / ".config").read_text().splitlines():
    raise ValueError("Marble fingerdown driver missing from configuration")
if not any(m.removeprefix("kernel/") == "drivers/input/fingerprint/xiaomi_fingerprint.ko"
           for m in (out / "modules.builtin").read_text().splitlines()):
    raise ValueError("Marble fingerdown driver not built into Image")
if b"xiaomi-fingerprint\0" not in image.read_bytes() or b"fingerdown\0" not in image.read_bytes():
    raise ValueError("Fingerprint OF match or attribute name missing from Image")
if os.environ["VARIANT"] == "nova":
    if b"v3.0.0-5a3ec414@builtin-new" not in image.read_bytes():
        raise ValueError("Nova version missing")
    marker = json.loads((repo / "config/nova-lock.json").read_text())["nova"]["version_marker"]
    if marker.encode() not in image.read_bytes():
        raise ValueError("Nova version marker missing")
    # These must survive as real kernel symbols for the in-tree hooks and the
    # KernelPatch bridge. They are hidden from /proc/kallsyms by
    # CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS, so only the ELF map can prove them.
    with (out / "System.map").open() as symbols:
        present = {fields[-1] for line in symbols if (fields := line.split())}
    wanted = {"ksu_init", "ksu_handle_setresuid", "susfs_init", "sukisu_kpm_bridge",
              "sukisu_compact_find_symbol", "__arm64_sys_truncate"}

    def has(name):
        # ThinLTO may internalize a global and append ".llvm.<hash>".
        return name in present or any(s.startswith(name + ".llvm.") for s in present)

    missing = sorted(name for name in wanted if not has(name))
    if missing:
        raise ValueError(f"Missing Nova symbols: {missing}")
else:
    if b"v3.0.0-5a3ec414@builtin-new" in image.read_bytes():
        raise ValueError("Unexpected Nova version in rootless Image")
    with (out / "System.map").open() as symbols:
        for line in symbols:
            if (fields := line.split()) and fields[-1].startswith(("ksu_", "kernelsu_", "susfs_", "sukisu_")):
                raise ValueError(f"Unexpected root symbol: {fields[-1]}")
if sys.argv[1:] == ["--cert-only"]:
    check_signer(out, image.read_bytes(), initial=True)
    sys.exit(0)
if sys.argv[1:]:
    raise SystemExit("Unexpected arguments")
dest.mkdir()
for f in (image, out / ".config", out / "Module.symvers", out / "System.map"):
    if not f.stat().st_size:
        raise ValueError(f"Empty {f}")
    shutil.copyfile(f, dest / f.name)

layout = json.loads((repo / "config/module-layout-reference.json").read_text())
required = {Path(r["path"]).name for entries in layout.values() for r in entries
            if r["path"].endswith(".ko") and r.get("payload_sha256")}
if len(required) != 441:
    raise ValueError("Unexpected module manifest")
names = set()
modules = []
rows = []
magic = None
for group, folder in [("kernel", out), ("external", root / "modules")]:
    for mod in sorted(folder.rglob("*.ko")):
        if mod.is_symlink() or not mod.is_file():
            raise ValueError(mod)
        if mod.name in names:
            raise ValueError(f"Duplicated module name: {mod.name}")
        names.add(mod.name)
        modules.append((mod, Path("modules") / group / mod.relative_to(folder)))
if required != names:
    raise ValueError(sorted(required ^ names))

sign_all(out, dest, image.read_bytes(), modules)
details = ["name\tsha256\tvermagic\tCMS"]
for mod, rel in modules:
    target = dest / rel
    value = subprocess.check_output(["modinfo", "-F", "vermagic", target], text=True).strip()
    if magic is None:
        magic = value
    if not value.startswith(release + " ") or value != magic:
        raise ValueError(f"vermagic mismatch: {rel}: {value!r} vs {magic!r}")
    if mod.name in ("msm_drm.ko", "sched-walt.ko"):
        symbols = subprocess.check_output(["llvm-nm", "--defined-only", target], text=True)
        actual = {s[-1].split(".llvm.")[0] for line in symbols.splitlines() if (s := line.split())}
        if mod.name == "msm_drm.ko":
            wanted = set((repo / "config/mi-display-symbols.txt").read_text().splitlines())
            if len(wanted) != 61:
                raise ValueError("Expected the 61 A3 symbols")
        else:
            wanted = {"do_core_ctl", "core_ctl_thread", "store_min_cpus", "store_max_cpus"}
        if wanted - actual:
            raise ValueError(f"Missing from {rel}: {sorted(wanted - actual)}")
    digest = sha256(target.read_bytes()).hexdigest()
    rows.append(f"{digest}  {rel}")
    details.append(f"{mod.name}\t{digest}\t{value}\tverified")
(dest / "verified-modules.tsv").write_text("\n".join(details) + "\n")
(dest / "modules.sha256").write_text("\n".join(rows) + "\n")
early = [r["path"] for r in layout["vendor_boot"]
         if r["path"].endswith(".ko") and r.get("payload_sha256")]
by_name = {mod.name: dest / rel for mod, rel in modules}
if len(set(early)) != 86 or len(early) != 86:
    raise ValueError("Invalid early module manifest")
for path in early:
    target = root / "early" / path
    target.parent.mkdir(parents=True, exist_ok=True)
    os.link(by_name[target.name], target)
wifi = by_name["qca_cld3_qca6490.ko"]
print("Signed Wi-Fi bytes:", wifi.stat().st_size)
if not 10_000_000 < wifi.stat().st_size < 20_000_000:
    raise ValueError("Check Wi-Fi debug stripping")
subprocess.run(["tar", "-I", "zstd -T2 -3", "-cf", dest / "early.tar.zst", "early"], cwd=root, check=True)
dtbo = Path(os.environ["RUNNER_TEMP"]) / "verified-dtbo.img"
shutil.copyfile(dtbo, dest / "dtbo.img")
if sha256((dest / "dtbo.img").read_bytes()).hexdigest() != "534314b025c7c039e57fc90307218a09e53a32d36bbcb47f964f6c06c8cdfca8":
    raise ValueError("DTBO changed after preflight")
summary = f"{len(rows)} CMS signatures verified against Image, 441/441 expected names, vermagic: {magic}"
print(summary)
with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
    print(summary, file=f)
subprocess.run(["tar", "-I", "zstd -T2 -3", "-cf", "modules.tar.zst", "modules"], cwd=dest, check=True)
with (dest / "SHA256SUMS").open("w") as manifest:
    for item in sorted([*dest.iterdir(), dest / "certs/signing_key.x509"]):
        if item.is_file() and item.name != "SHA256SUMS":
            import hashlib
            with item.open("rb") as data:
                print(hashlib.file_digest(data, "sha256").hexdigest(), " ", item.relative_to(dest), sep="", file=manifest)
