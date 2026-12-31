"""Refresh the two driver sets in the wired-fingerprint Recovery installer."""
import argparse
import copy
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import tempfile
import urllib.request
import zipfile

from marble_kmi import compare, inspect, require, unpack

TEMPLATE = "9378ccaeacd7ab8063024b8beec0cc9fc149d63e4a6bbec63222f4e8b6fe755e"
OUTPUT = "Marble-6.6.167-TEST.zip"
NOVA = "6.6.167-4k-marble-r1"
SKYWARD = "https://github.com/AMD178B/skyward/releases/download/marble-v0.6.1-ota4/skyward-v0.6.1-marble.img"
RECOVERY_SHA = "64200f5c29ff40f356306001be9cdb7fb1e173751dd18eed4336f9441c09b0f3"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def replace(data, old, new):
    require(data.count(old) == 1, old)
    return data.replace(old, new)


def acm_aliases(index, module):
    # Keep the template priority and include the new CH34x device matches.
    anchor = b"alias usb:v1A86p55D3d*dc*dsc*dp*ic*isc*ip*in* cdc_acm\n"
    lines = [b"usb:v1A86p55D4d*dc*dsc*dp*ic*isc*ip*in*",
             b"usb:v1A86p55DEd*dc*dsc*dp*ic02isc*ip*in*"]
    extra = b""
    for alias in lines:
        require(b"alias=" + alias + b"\0" in module and alias not in index, alias)
        extra += b"alias " + alias + b" cdc_acm\n"
    return replace(index, anchor, anchor + extra)


def variant_payload(template, changes, variant, src, report):
    release = report["vermagic"].split()[0]
    if variant == "rootless":
        require(re.fullmatch(r"6\.6\.167-android15-8-g[0-9a-f]{12}-4k", release), release)
    else:
        require(release == NOVA, release)
    image = (src / "Image").read_bytes()
    require(digest(image) == report["image"], "Image changed")
    require((b"v3.0.0-5a3ec414@builtin-new" in image) == (variant == "nova"), variant)
    require(report["dtbo"] == digest(template.read("hardware/HyperT.img")), "DTBO")
    prefix = f"payload/{variant}/"
    layout = json.loads(template.read(prefix + "module-layout.json"))
    blob = io.BytesIO()
    seen = set()
    with zipfile.ZipFile(io.BytesIO(template.read(prefix + "components.zip"))) as old, \
            zipfile.ZipFile(blob, "w", zipfile.ZIP_DEFLATED, compresslevel=4) as new:
        recipe = json.loads(old.read("recipe.json"))

        def store(name, data):
            require(name.split("/")[1] == digest(data), name)
            if name not in seen:
                seen.add(name)
                new.writestr(name, data)

        dtb = recipe["vendor_boot"]["dtb"]
        store(dtb, old.read(dtb))
        for entry in recipe["filesystem"]["vendor"].values():
            name = entry["payload"]
            store(name, old.read(name))
        late = dict(unpack(src, "modules"))
        for early, part, actions, modules in (
            (False, "vendor_dlkm", recipe["filesystem"]["vendor_dlkm"], late),
            (True, "vendor_boot", recipe["vendor_boot"]["paths"], dict(unpack(src, "early"))),
        ):
            require(actions.keys() == layout[part].keys(), part)
            require({Path(p).name for p in actions if p.endswith(".ko")} == modules.keys(), part)
            for path, action in actions.items():
                name = Path(path).name
                data = modules[name] if path.endswith(".ko") else old.read(action["payload"])
                if not early and name == "modules.alias":
                    data = acm_aliases(data, late["cdc-acm.ko"])
                if name in modules:
                    require(data == late[name], name)
                key = "files/" + digest(data)
                store(key, data)
                action["payload"] = key
                if early:
                    layout[part][path][6] = len(data)
                else:
                    layout[part][path]["sha256"] = digest(data)
        new.writestr("recipe.json", encode(recipe))
    changes[f"kernels/{variant}"] = image
    changes[prefix + "components.zip"] = blob.getvalue()
    changes[prefix + "module-layout.json"] = encode(layout)
    return dict(image=digest(image), release=release, cert=report["certificate"],
                components=digest(blob.getvalue()), layout=digest(encode(layout)),
                dtb=dtb.split("/")[1])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recovery", type=Path, help="Local copy of the pinned Skyward OTA4 image")
    for name in ("template", "rootless", "nova"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    with args.template.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == TEMPLATE, "Wrong template")
        with zipfile.ZipFile(stream) as template:
            changes = {}
            profile = json.loads(template.read("profile.json"))
            with (args.recovery.open("rb") if args.recovery else urllib.request.urlopen(SKYWARD, timeout=120)) as f:
                recovery = f.read(104857601)
            require(len(recovery) == 104857600 and digest(recovery) == RECOVERY_SHA, "Wrong Skyward image")
            changes["recovery/skyward-v4"] = recovery[:-64].rstrip(b"\0")
            changes["recovery/skyward-avb-footer"] = recovery[-64:]
            profile["recovery_sha256"] = RECOVERY_SHA
            del profile["run50038931314"]
            profile["release_revision"] = "6.6.167-TEST"
            bindings = profile["builds"] = {}
            reports = []
            for variant in ("rootless", "nova"):
                src = getattr(args, variant)
                with tempfile.TemporaryDirectory() as td:
                    report = inspect(src, Path(td))
                reports.append(report)
                bindings[variant] = variant_payload(template, changes, variant, src, report)
            for target in reports:
                for source in reports:
                    require(compare(target, source)["kmi"] == "STATIC_MATCH", "KMI drift")
            require(bindings["nova"]["cert"] != bindings["rootless"]["cert"], "Reused signer")
            changes["profile.json"] = encode(profile)
            stage = replace(template.read("stage/stage.py"), b'config["run50038931314"]',
                            b'config["builds"]')
            changes["stage/stage.py"] = replace(stage, b'kernel_name(kernel) != "6.6.165-4k-marble-r1"',
                                                b'kernel_name(kernel) != binding["release"]').replace(b"6.6.165 module", b"6.6.167 module")
            prompt = '    option=$(choose "选择 6.6.165'.encode()
            warning = '    ui "不保证保留其他 Root 方案 / Other root methods may stop working"\n'
            changes["install.sh"] = replace(template.read("install.sh"), prompt, warning.encode() + prompt).replace(b"6.6.165", b"6.6.167 TEST")
            require(changes["install.sh"].count(b"Skyward 0.6.1 AMD178B") == 2, "Recovery prompt")
            changes["install.sh"] = changes["install.sh"].replace(b"Skyward 0.6.1 AMD178B",
                                                                  b"Skyward 0.6.1 OTA4 AMD178B")
            require(set(changes) <= set(template.namelist()), "Unexpected installer layout")
            with tempfile.TemporaryDirectory(dir=".") as work:
                temp = Path(work) / OUTPUT
                with zipfile.ZipFile(temp, "w") as out:
                    for info in template.infolist():
                        name = info.filename
                        data = changes[name] if name in changes else template.read(name)
                        out.writestr(copy.copy(info), data, compresslevel=4)
                with zipfile.ZipFile(temp) as check:
                    require(check.namelist() == template.namelist(), "Entry order")
                    for name in check.namelist():
                        expected = changes[name] if name in changes else template.read(name)
                        require(check.read(name) == expected, name)
                with temp.open("rb") as src, Path(OUTPUT).open("xb") as dst:
                    shutil.copyfileobj(src, dst)
                with Path(OUTPUT).open("rb") as f:
                    print(hashlib.file_digest(f, "sha256").hexdigest(), " ", OUTPUT, sep="")


if __name__ == "__main__":
    main()
