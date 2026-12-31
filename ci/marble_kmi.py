"""Check a 6.6 boot candidate against intact vendor module sets. Linux host only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess as sp
import tarfile
import tempfile

from marble_sign import image_cert, check_cms

REPO = Path(__file__).resolve().parents[1]
FROZEN = REPO / "config/kernels/marble66-kmi.tsv"
EXPECTED = "6.6.167-4k-marble-r1 SMP preempt mod_unload modversions aarch64"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def unpack(source, prefix):
    with sp.Popen(["zstd", "-dc", source / (prefix + ".tar.zst")], stdout=sp.PIPE) as proc:
        with tarfile.open(fileobj=proc.stdout, mode="r|") as archive:
            for member in archive:
                if member.isdir():
                    continue
                p = Path(member.name)
                require(member.isfile() and p.parts[0] == prefix and ".." not in p.parts
                        and p.suffix == ".ko" and 0 < member.size <= 64 << 20, member.name)
                yield p.name, archive.extractfile(member).read()
        proc.stdout.read()
        require(proc.wait() == 0, "zstd failed")


def table(path):
    result = {}
    for line in path.read_text().splitlines():
        crc, name, owner, kind, *ns = line.split()
        if owner == "vmlinux":
            require(name not in result, name)
            result[name] = [crc, kind, *ns]
    return result


def symbols(module, option):
    result = sp.run(["modprobe", option, module], capture_output=True, text=True,
                    env=dict(os.environ, LC_ALL="C"))
    if result.returncode:
        if option == "--show-exports" and "No data available" in result.stderr:
            require("__ksymtab " not in sp.check_output(["readelf", "-SW", module], text=True),
                    module.name)
            return {}
        raise ValueError(result.stderr)
    entries = {}
    for line in result.stdout.splitlines():
        crc, name = line.split()
        require(name not in entries and crc.startswith("0x"), line)
        entries[name] = crc
    return entries


def inspect(source, tmp):
    manifest = dict(reversed(line.split()) for line in (source/"SHA256SUMS").read_text().splitlines())
    for name in (".config", "Image", "System.map", "Module.symvers", "modules.tar.zst",
                 "early.tar.zst", "dtbo.img", "certs/signing_key.x509"):
        with (source/name).open("rb") as fp:
            require(hashlib.file_digest(fp, "sha256").hexdigest() == manifest[name], name)
    config = (source/".config").read_text().splitlines()
    for key in ("MODVERSIONS", "MODULE_SIG", "MODULE_SIG_PROTECT"):
        require(f"CONFIG_{key}=y" in config, key)
    image = (source/"Image").read_bytes()
    require(b"Linux version 6.6." in image, "outside marble 6.6")
    cert = source/"certs/signing_key.x509"
    der = image_cert(image, (source/"System.map").read_text(), cert.read_bytes())
    pem = tmp/"source.pem"
    sp.run(["openssl", "x509", "-inform", "DER", "-in", cert, "-out", pem], check=True)
    layout = json.loads((REPO/"config/module-layout-reference.json").read_text())
    def names(rows):
        return {Path(row["path"]).name for row in rows
                if row["path"].endswith(".ko") and row.get("payload_sha256")}
    expected = names(sum(layout.values(), []))
    early = names(layout["vendor_boot"])
    require(len(expected) == 441 and len(early) == 86, "layout")
    kernel = table(source/"Module.symvers")
    exports, imports, hashes = {}, {}, {}
    magic = set()
    for name, data in unpack(source, "modules"):
        require(name in expected and name not in hashes, name)
        check_cms(data, pem, tmp)
        hashes[name] = hashlib.sha256(data).digest()
        module = tmp/name
        module.write_bytes(data)
        magic.add(sp.check_output(["modinfo", "-F", "vermagic", module], text=True).strip())
        for sym, crc in symbols(module, "--show-exports").items():
            require(sym not in kernel and sym not in exports, sym)
            exports[sym] = crc
        imports[name] = symbols(module, "--dump-modversions")
        require("module_layout" in imports[name], name)
    require(hashes.keys() == expected and len(magic) == 1, "module set or vermagic")
    vm = magic.pop()
    require(vm.startswith("6.6.") and ("Linux version "+vm.split()[0]+" ").encode() in image, vm)
    for name, data in unpack(source, "early"):
        early.remove(name)
        require(hashlib.sha256(data).digest() == hashes[name], name)
    require(not early, early)
    used = {}
    for mod, refs in imports.items():
        for name, crc in refs.items():
            if name in kernel:
                used[name] = kernel[name]
                actual = kernel[name][0]
            else:
                actual = exports.get(name)
            require(actual == crc, (mod, name, crc, actual))
    return dict(image=manifest["Image"], certificate=hashlib.sha256(der).hexdigest(),
                dtbo=manifest["dtbo.img"], vermagic=vm, modules=len(imports), early=86,
                imports=sum(map(len, imports.values())), used=used, kernel=kernel,
                module_exports=sorted(exports), forced="CONFIG_MODULE_SIG_FORCE=y" in config)


def compare(target, source):
    changes = {n: [v, target["kernel"].get(n)] for n, v in source["used"].items()
               if target["kernel"].get(n) != v}
    collisions = sorted(set(source["module_exports"]) & target["kernel"].keys())
    reasons = []
    if changes or collisions:
        reasons.append("symbol contract")
    if source["dtbo"] != target["dtbo"]:
        reasons.append("dtbo")
    # inspect() requires MODVERSIONS and module_layout for every module.
    # Mirror same_magic only for the two supported release families.
    def magic(value):
        import re
        version, _, flags = value.partition(" ")
        if flags == EXPECTED.partition(" ")[2] and (
                value in (EXPECTED, EXPECTED.replace("6.6.167-", "6.6.165-")) or
                re.fullmatch(r"6\.6\.16[57]-android15-8-g[0-9a-f]{12}(?:-4k)?", version)):
            return flags
        return value
    if magic(source["vermagic"]) != magic(target["vermagic"]):
        reasons.append("vermagic")
    same = source["certificate"] == target["certificate"]
    return dict(kmi="BLOCKED" if reasons else "STATIC_MATCH", reasons=reasons,
                changes=changes, collisions=collisions, same_certificate=same,
                cross_load="UNTESTED", target_force=target["forced"],
                runtime_policy="REVIEW_REQUIRED" if not same else "NOT_TESTED")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", nargs="+", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    rows = []
    for folder in args.archives:
        with tempfile.TemporaryDirectory() as td:
            row = inspect(folder, Path(td))
        print(folder.name, row["modules"], row["early"], row["imports"], len(row["used"]), flush=True)
        rows.append(row)
    frozen = table(FROZEN)
    require(len(frozen) == 3427, "incomplete baseline")
    reserved = FROZEN.with_name("marble66-module-exports.txt").read_text().splitlines()
    require(len(set(reserved)) == 3129, "incomplete module exports")
    baseline = dict(used=frozen, module_exports=reserved, vermagic=EXPECTED, certificate=None,
                    dtbo="534314b025c7c039e57fc90307218a09e53a32d36bbcb47f964f6c06c8cdfca8")
    for row in rows:
        row["additional_kernel_imports"] = sorted(row["used"].keys() - frozen.keys())
    checks = []
    for i, target in enumerate(rows):
        for j, source in enumerate([*rows, baseline]):
            test = compare(target, source)
            if source is baseline:
                test.pop("same_certificate")
                test.pop("runtime_policy")
            checks.append(dict(target=i, source="frozen" if source is baseline else j, **test))
    for row in rows:
        del row["kernel"]
    args.out.write_text(json.dumps(dict(sets=rows, checks=checks), indent=2, sort_keys=True)+"\n")
    if any(test["kmi"] != "STATIC_MATCH" for test in checks):
        raise SystemExit("KMI drift: inspect report before integration")


if __name__ == "__main__":
    main()
