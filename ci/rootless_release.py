"""Pin the assembled kernel tree, independent of the build host."""
from datetime import datetime, timezone
import os
import re
import subprocess


def git(src, *args):
    return subprocess.check_output(["git", "-C", src, *args], text=True).strip()


def snapshot(src, lock):
    parent = lock["sources"]["kernel"]["revision"]
    if git(src, "rev-parse", "HEAD") != parent:
        raise ValueError("Unexpected kernel base")
    git(src, "add", "-A")
    tree = git(src, "write-tree")
    if tree != lock["rootless_tree"]:
        raise ValueError(f"Unexpected assembled kernel tree {tree}")
    stamp = git(src, "show", "-s", "--format=%ct", parent) + " +0000"
    env = dict(os.environ)
    for role in ("AUTHOR", "COMMITTER"):
        env.update({f"GIT_{role}_NAME": "Marble build",
                    f"GIT_{role}_EMAIL": "kernel@build.invalid",
                    f"GIT_{role}_DATE": stamp})
    rev = subprocess.check_output(
        ["git", "-C", src, "commit-tree", tree, "-p", parent, "-m",
         "build: snapshot the pinned Rootless sources"], env=env, text=True).strip()
    git(src, "update-ref", "--no-deref", "HEAD", rev, parent)
    release(src)


def release(src):
    if git(src, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("Dirty kernel tree")
    common = (src / "build.config.common").read_text()
    branch = re.search(r"^BRANCH=(android\d+)-6\.6$", common, re.M)[1]
    generation = re.search(r"^KMI_GENERATION=(\d+)$", common, re.M)[1]
    return f"-{branch}-{generation}-g{git(src, 'rev-parse', 'HEAD')[:12]}"


def configured_release(root):
    config = (root / "out/.config").read_text().splitlines()
    if "CONFIG_ARM64_4K_PAGES=y" not in config:
        raise ValueError("Marble requires ARM64 4 KiB pages")
    return release(root / "src") + "-4k"


def configure(root):
    src = root / "src"
    epoch = git(src, "show", "-s", "--format=%ct")
    date = datetime.fromtimestamp(int(epoch), timezone.utc)
    flags = f"-ffile-prefix-map={root}=. -fdebug-prefix-map={root}=."
    os.environ.update(KBUILD_BUILD_USER="kernel", KBUILD_BUILD_HOST="build",
                      KBUILD_BUILD_VERSION="1", SOURCE_DATE_EPOCH=epoch,
                      KBUILD_BUILD_TIMESTAMP=date.strftime("%a %b %d %T UTC %Y"),
                      KCPPFLAGS=flags, KAFLAGS=flags)

if __name__ == "__main__":
    import json
    from pathlib import Path

    lockfile = Path(__file__).resolve().parents[1] / "config/upstream-lock.json"
    snapshot(Path("src"), json.loads(lockfile.read_text()))
