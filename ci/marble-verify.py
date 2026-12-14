"""Check the actual arm64 Image banner and all in-tree and external modules."""
from pathlib import Path
from hashlib import sha256
import json
import os
import shutil
import subprocess

repo = Path(__file__).resolve().parents[1]
root = Path(os.environ["RUNNER_TEMP"]) / "marble"
out = root / "out"
dest = root / "artifacts"
dest.mkdir()
release = (out / "include/config/kernel.release").read_text().strip()
expected = json.loads((repo / "config/upstream-lock.json").read_text())["kernel_release"]
image = out / "arch/arm64/boot/Image"
if release != expected or f"Linux version {release} ".encode() not in image.read_bytes():
    raise ValueError(f"Image banner / kernel.release mismatch: {release}, expected {expected}")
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
rows = []
magic = None
for group, folder in [("kernel", out), ("external", root / "modules")]:
    for mod in sorted(folder.rglob("*.ko")):
        if mod.is_symlink() or not mod.is_file():
            raise ValueError(mod)
        value = subprocess.check_output(["modinfo", "-F", "vermagic", mod], text=True).strip()
        if magic is None:
            magic = value
        if not value.startswith(release + " ") or value != magic:
            raise ValueError(f"vermagic mismatch: {mod}: {value!r} vs {magic!r}")
        rel = Path("modules") / group / mod.relative_to(folder)
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        os.link(mod, target)
        names.add(mod.name)
        rows.append(f"{sha256(mod.read_bytes()).hexdigest()}  {rel}")
if required - names:
    raise ValueError(sorted(required - names))
(dest / "modules.sha256").write_text("\n".join(rows) + "\n")
summary = f"{len(rows)} modules checked, 441/441 expected names, vermagic: {magic}"
print(summary)
with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
    print(summary, file=f)
subprocess.run(["tar", "-I", "zstd -T2 -3", "-cf", "modules.tar.zst", "modules"], cwd=dest, check=True)
with (dest / "SHA256SUMS").open("w") as manifest:
    for item in sorted(dest.iterdir()):
        if item.is_file() and item.name != "SHA256SUMS":
            import hashlib
            with item.open("rb") as data:
                print(hashlib.file_digest(data, "sha256").hexdigest(), " ", item.name, sep="", file=manifest)
