"""Build KernelPatch for the Nova variant and patch the kernel Image.

The image patch runs on the built Image before the certificate check, so the
certificate extracted from the patched Image is what the later module
signature verification uses. Rootless never runs this script.
"""
from hashlib import sha256
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import time

repo = Path(__file__).resolve().parents[1]
lock = json.loads((repo / "config/nova-lock.json").read_text())["kernelpatch"]
root = Path(os.environ["RUNNER_TEMP"]) / "marble"
work = root / "kernelpatch"
image = root / "out" / "arch/arm64/boot/Image"


def run(*args, **kwargs):
    print("+", " ".join(str(a) for a in args), flush=True)
    subprocess.run(list(args), check=True, **kwargs)


def fetch(url, rev, dest):
    if dest.exists():
        shutil.rmtree(dest)
    run("git", "init", "-q", str(dest))
    for delay in (2, 8, 16):
        if subprocess.run(["git", "-C", str(dest), "fetch", "-q", "--depth=1",
                           "--no-tags", url, rev]).returncode == 0:
            break
        time.sleep(delay)
    else:
        raise RuntimeError(f"cannot fetch {url} {rev}")
    run("git", "-C", str(dest), "checkout", "-q", "--detach", rev)
    got = subprocess.check_output(["git", "-C", str(dest), "rev-parse", "HEAD"], text=True).strip()
    if got != rev:
        raise ValueError(f"{url}: {got} != {rev}")


def main():
    src = work / "src"
    fetch(lock["url"], lock["revision"], src)
    kpimg = src / "kernel/kpimg"
    # Cross-build kpimg with the distro AArch64 toolchain. The plain gcc driver
    # emits a PIE/GOT object that the kernel image loader cannot patch in.
    run("make", "-C", str(src / "kernel"), "clean", "TARGET_COMPILE=aarch64-linux-gnu-",
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    run("make", "-C", str(src / "kernel"), "-j4", "kpimg",
        "TARGET_COMPILE=aarch64-linux-gnu-",
        "CC=aarch64-linux-gnu-gcc -fno-pic -fno-pie -fno-stack-protector",
        env={**os.environ, "SOURCE_DATE_EPOCH": os.environ.get("SOURCE_DATE_EPOCH", "1795089600")})
    if not kpimg.is_file():
        raise ValueError("kpimg build produced no output")

    tools = work / "kptools"
    run("cmake", "-S", str(src / "tools"), "-B", str(tools), "-DCMAKE_BUILD_TYPE=Release")
    run("cmake", "--build", str(tools), "-j4")
    kptools = tools / "kptools"
    if not kptools.is_file():
        raise ValueError("kptools build produced no output")

    before = sha256(image.read_bytes()).hexdigest()
    patched = work / "Image.patched"
    if patched.exists():
        patched.unlink()
    # No superkey: predata_init() generates a random one at boot. The SukiSU
    # KPM channel authenticates only on the magic tags and EL1h pstate, so a
    # preset key would add a static secret without any benefit.
    run(kptools, "-p", "-i", image, "-k", kpimg, "-o", patched)
    report = subprocess.check_output([str(kptools), "-l", "-i", str(patched)], text=True)
    if "patched=true" not in report:
        raise ValueError(report)
    if "version=0xe00" not in report or "arch=arm64" not in report:
        raise ValueError(report)
    os.replace(patched, image)
    after = sha256(image.read_bytes()).hexdigest()
    if before == after:
        raise ValueError("Image unchanged by KernelPatch")
    for line in report.splitlines():
        if line.startswith(("banner=", "patched=", "version=", "config=", "arch=")):
            print(line)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print("## KernelPatch\n", file=summary)
        print(f"- kpimg {lock['version']} ({lock['image_version']}) from `{lock['revision'][:12]}`",
              file=summary)
        print(f"- Image sha256 before: `{before}`", file=summary)
        print(f"- Image sha256 after: `{after}`", file=summary)
    print("Image sha256 before:", before)
    print("Image sha256 after:", after)
    return 0


if __name__ == "__main__":
    if sys.argv[1:]:
        raise SystemExit("unexpected arguments")
    raise SystemExit(main())
