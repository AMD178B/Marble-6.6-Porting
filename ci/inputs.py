"""Download fixed public inputs. No build products or keys are reused."""
import hashlib
import json
from pathlib import Path
import subprocess as sp
import sys
from clang_manifest import manifest

inputs = Path(sys.argv[1])
lock = json.loads((Path(__file__).resolve().parents[1] / "config/upstream-lock.json").read_text())
for name in ("kernel", "vendor_modules"):
    source = lock["sources"][name]
    folder = inputs / name
    rev = source["revision"]
    if not folder.exists():
        sp.run(["git", "init", "-q", "--bare", folder], check=True)
    git = ["git", "-C", folder]
    if sp.call(git + ["cat-file", "-e", rev + "^{commit}"], stderr=sp.DEVNULL):
        sp.run(git + ["fetch", "--depth=1", "--no-tags", source["url"], rev], check=True)
    sp.run(git + ["update-ref", "refs/heads/base", rev], check=True)

base = "https://raw.githubusercontent.com/BaSO4X/marble_rom_build/"
layout = base + "53db2d2bd5ddc359b20463b5af733cf261aa63f0/"
vendor = base + "edf21a60ddcf5fa0d52ed804d508136044fce12f/"
index = layout + "files/kernel66/vendor_dlkm/lib/modules/"
clang = lock["sources"]["clang"]
archive = "{url}/+archive/{revision}/{toolchain}.tar.gz".format(**clang)
files = {
    "clang.tar.gz": (archive, "4243b7960a731ea033243c14840e652d8d10b9ce85d26f0b315bb138c2a58f78"),
    "edf.img": (vendor + "firmware/images/vendor_boot.img",
                "f8bbf2385e64ba7048378193623e4002e3537cbd0f951851e13fe23ab6c6baf8"),
    "dtbo.img": (layout + "firmware/images/dtbo.img",
                 "534314b025c7c039e57fc90307218a09e53a32d36bbcb47f964f6c06c8cdfca8"),
    "modules.load": (index + "modules.load", "14dc36320c49b92ddee1d9d4b9a1b131898275e51b5e667121e0df8aa8ebda7f"),
    "modules.load.gki": (index + "modules.load.gki", "a7ea6d6bf988a196087c4e9eba9ba6b04b70c5c1532d8e40b39e3e6ba9e7c5a4"),
    "modules.blocklist": (index + "modules.blocklist", "5638fe1e09453e8e667be3105f1537ad57048ef469671df6698761d8dd53afbf"),
}
for name, (url, digest) in files.items():
    target = inputs / name
    path = target if target.exists() else target.with_suffix(".partial")
    if path != target:
        sp.run(["curl", "-fLsS", "--retry", "3", url, "-o", path], check=True)
    if name == "clang.tar.gz":
        actual = manifest(path)
    else:
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != digest:
        raise ValueError("Unexpected input " + name)
    if path != target:
        path.rename(target)
    print("Verified", name)
