"""Build a local developer archive from one verified Rootless batch."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import struct
import subprocess as sp
import tarfile
import tempfile
import zipfile
from marble_sign import image_cert, check_cms

repo = Path(__file__).resolve().parents[1]
release = "6.6.165-android15-8-gce481140b0b3-4k"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def manifest(path):
    return {name: value for value, name in
            (row.split(None, 1) for row in path.read_text().splitlines())}


def unpack(path):
    modules = {}
    with sp.Popen(["zstd", "-dc", path], stdout=sp.PIPE) as proc:
        with tarfile.open(fileobj=proc.stdout, mode="r|") as stream:
            for entry in stream:
                if entry.isfile() and entry.name.endswith(".ko"):
                    name = Path(entry.name).name
                    check(name not in modules, name)
                    modules[name] = stream.extractfile(entry).read()
        check(proc.wait() == 0, path)
    return modules


def layout(inputs):
    raw = (inputs / "edf.img").read_bytes()
    check(digest(raw) == "f8bbf2385e64ba7048378193623e4002e3537cbd0f951851e13fe23ab6c6baf8", "layout")
    size = struct.unpack_from("<I", raw, 24)[0]
    offset = 4096 + ((size + 4095) & ~4095)
    dtb = raw[offset:offset + struct.unpack_from("<I", raw, 2100)[0]]
    check(dtb.startswith(b"\xd0\x0d\xfe\xed"), "DTB")
    data = sp.check_output(["lz4", "-dc"], input=raw[4096:4096 + size])
    early, meta = {}, {}
    pos = 0
    while True:
        check(data[pos:pos+6] == b"070701", pos)
        count = int(data[pos+54:pos+62], 16)
        length = int(data[pos+94:pos+102], 16)
        name = data[pos+110:pos+109+length].decode()
        if name == "TRAILER!!!":
            break
        start = (pos + 110 + length + 3) & ~3
        pos = (start + count + 3) & ~3
        if Path(name).parent == Path("lib/modules"):
            key = Path(name).name
            if key.endswith(".ko"):
                early[key] = data[start:start+count]
            elif key.startswith("modules."):
                meta[key] = data[start:start+count]
    check(len(early) == 86 and len(meta) == 4, "early layout")
    late = {name: (inputs / name).read_bytes() for name in
            ("modules.load", "modules.load.gki", "modules.blocklist")}
    return dtb, early, meta, late


def active(data):
    return [s for row in data.decode().splitlines() if (s := row.split("#")[0].strip())]


def depgraph(data, prefix):
    graph = {}
    for line in active(data):
        name, rest = line.split(":", 1)
        for item in [name, *rest.split()]:
            check(item == prefix + Path(item).name, item)
        graph[Path(name).name] = set(map(lambda x: Path(x).name, rest.split()))
    return graph


def partition(part, mods, meta, files, tmp):
    prefix = ("/" if part == "vendor_boot" else "/vendor_dlkm/") + "lib/modules/"
    root = tmp / part
    base = root / "lib/modules" / release
    folder = base / "kernel"
    folder.mkdir(parents=True)
    for name, data in mods.items():
        (folder / name).write_bytes(data)
    for name in ("modules.builtin", "modules.builtin.modinfo"):
        (base / name).touch()
    (base / "modules.order").write_text("".join("kernel/" + n + "\n" for n in sorted(mods)))
    sp.run(["depmod", "-b", root, "-F", tmp / "System.map", "-a", release], check=True)
    actual = depgraph((base / "modules.dep").read_bytes(), "kernel/")
    check(actual.keys() == mods.keys(), part)
    for key in ("modules.dep", "modules.softdep", "modules.alias"):
        data = (base / key).read_bytes()
        if key == "modules.dep":
            data = data.replace(b"kernel/", prefix.encode())
            check(depgraph(data, prefix) == actual, key)
        meta[key] = data
    for key, data in meta.items():
        if key.startswith("modules.load"):
            seq = active(data)
            def ident(name):
                return Path(name).name.removesuffix(".ko").replace("-", "_")
            names = {ident(n) for n in mods}
            missing = {ident(n) for n in seq} - names
            check(len(names) == len(mods) and not missing, (key, missing))
            print(part, key, len(seq))
    for n, values in actual.items():
        check(values <= mods.keys() and n not in values, n)
    for name, data in {**mods, **meta}.items():
        files[part + "/lib/modules/" + name] = data
    return folder


def validate(files, mods, folder, tmp):
    der = files["certs/signing_key.x509"]
    image_cert(files["Image"], files["System.map"].decode(), der)
    pem = tmp / "public.pem"
    pem.write_bytes(sp.check_output(["openssl", "x509", "-inform", "DER"], input=der))
    providers = {s: int(crc, 16) for line in files["Module.symvers"].decode().splitlines()
                 for crc, s, owner, *_ in [line.split()] if owner == "vmlinux"}
    refs = []
    magic = set()
    for n, data in mods.items():
        check_cms(data, pem, tmp)
        path = folder / n
        magic.add(sp.check_output(["modinfo", "-F", "vermagic", path]).strip())
        result = sp.run(["modprobe", "--show-exports", path], capture_output=True, text=True)
        if result.returncode:
            check("No data available" in result.stderr and
                  "__ksymtab " not in sp.check_output(["readelf", "-SW", path], text=True), n)
        for row in result.stdout.splitlines():
            crc, symbol = row.split()[:2]
            check(symbol not in providers, symbol)
            providers[symbol] = int(crc, 16)
        versions = sp.check_output(["modprobe", "--dump-modversions", path], text=True)
        check("module_layout" in versions, n)
        for line in versions.splitlines():
            crc, symbol = line.split()[:2]
            refs.append((n, symbol, int(crc, 16)))
    check(len(magic) == 1 and magic.pop().split()[0] == release.encode(), "vermagic")
    for n, s, crc in refs:
        check(providers.get(s) == crc, (n, s))
    check("mi_dcvs_arbi_step" not in providers, "DDR profile")
    print("CMS + vermagic", len(mods), "imports", len(refs), "providers", len(providers))
    return len(refs)


def pack(args, tmp):
    batch = args.batch
    for name, sha in manifest(batch / "SHA256SUMS").items():
        check(digest((batch / name).read_bytes()) == sha, name)
    files = {n: (batch / n).read_bytes() for n in
             ("Image", "System.map", "Module.symvers", "certs/signing_key.x509")}
    files["config"] = (batch / ".config").read_bytes()
    files["dtbo/dtbo.img"] = (batch / "dtbo.img").read_bytes()
    check(digest(files["dtbo/dtbo.img"]) == "534314b025c7c039e57fc90307218a09e53a32d36bbcb47f964f6c06c8cdfca8", "dtbo")
    check(("Linux version " + release + " (kernel@build)").encode() in files["Image"], "banner")
    check({b"CONFIG_ARM64_4K_PAGES=y", b"CONFIG_SECURITY_SELINUX=y", b"# CONFIG_KSU is not set",
           b"CONFIG_MODVERSIONS=y", b"CONFIG_MODULE_SIG=y", b"CONFIG_DEBUG_INFO_BTF=y",
           b"# CONFIG_MI_DCVS_ARBI is not set"}
          <= set(files["config"].splitlines()), "config")
    files["dtb/dtb"], ref, early_meta, late_meta = layout(args.inputs)
    mods = unpack(batch / "modules.tar.zst")
    early = unpack(batch / "early.tar.zst")
    check(len(mods) == 441 and early == {k: mods[k] for k in ref}, "early")
    expected = {Path(n).name: h for n, h in manifest(batch / "modules.sha256").items()}
    check({k: digest(v) for k,v in mods.items()} == expected, "inventory")
    (tmp / "System.map").write_bytes(files["System.map"])
    partition("vendor_boot", early, early_meta, files, tmp)
    folder = partition("vendor_dlkm", mods, late_meta, files, tmp)
    imports = validate(files, mods, folder, tmp)
    files["README.md"] = (repo / "README.md").read_bytes()
    files["BUILD.json"] = (json.dumps(dict(
        profile="AOSP_ROOTLESS", revision=args.commit, release=release,
        sources=json.loads((repo / "config/upstream-lock.json").read_text()),
        snapshot=sp.check_output(["git", "-C", batch.parent / "src", "rev-parse", "HEAD"], text=True).strip(),
        image_sha256=digest(files["Image"]), config_sha256=digest(files["config"]),
        cert_sha256=digest(files["certs/signing_key.x509"]),
        modules_sha256=digest((batch / "modules.sha256").read_bytes()),
        module_count=len(mods), early_count=len(early), crc_checks=imports,
        toolchain=(batch.parent / "clang-version.txt").read_text().splitlines()[0]),
        indent=2) + "\n").encode()
    for n,b in files.items():
        check(not any(p in b for p in (b"/home/", b"/mnt/c/", b"C:\\Users\\", b"BEGIN PRIVATE KEY")), n)
    files["Image.gz"] = gzip.compress(files["Image"], compresslevel=6, mtime=0)
    files["SHA256SUMS"] = "".join(f"{digest(files[n])}  {n}\n" for n in sorted(files)).encode()
    target = args.output / "Marble-6.6.165-AOSP-Rootless-4K.zip"
    stage = target.with_suffix(".partial")
    with zipfile.ZipFile(stage, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        for name in sorted(files):
            z.writestr(name, files[name])
    with zipfile.ZipFile(stage) as z:
        check(sorted(files) == z.namelist(), "names")
        for n, data in files.items():
            check(z.read(n) == data, n)
    stage.replace(target)
    line = digest(target.read_bytes()) + "  " + target.name
    target.with_suffix(".zip.sha256").write_text(line + "\n")
    print(line)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for arg in ("batch", "inputs", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("commit")

    with tempfile.TemporaryDirectory() as work:
        pack(parser.parse_args(), Path(work))
