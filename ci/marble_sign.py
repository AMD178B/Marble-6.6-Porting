"""Sign copies only. Verify each detached CMS using the certificate in Image."""
from hashlib import sha256
from pathlib import Path
import struct
import subprocess as sp
import tempfile

TRAILER = b"~Module signature appended~\n"


def image_cert(image, system_map):
    want = {"_text", "system_certificate_list", "system_certificate_list_size"}
    symbols = {s[2]: int(s[0], 16) for line in system_map.splitlines()
               if len(s := line.split()) == 3 and s[2] in want}
    start = symbols["system_certificate_list"] - symbols["_text"]
    size_at = symbols["system_certificate_list_size"] - symbols["_text"]
    if image[56:60] != b"ARMd" or not 0 < start < size_at <= len(image) - 8:
        raise ValueError("Unexpected arm64 certificate offsets")
    size, = struct.unpack_from("<Q", image, size_at)
    if not 0 < size <= size_at - start:
        raise ValueError("Invalid kernel certificate list size")
    return image[start:start + size]


def check_cms(data, public_pem, tmp):
    if not data.endswith(TRAILER):
        raise ValueError("Missing module signature")
    end = len(data) - len(TRAILER) - 12
    kind, size = struct.unpack_from(">2xB5xI", data, end)
    if kind != 2 or not 0 < size < end:
        raise ValueError("Bad module signature header")
    payload = data[:end - size]
    if payload.endswith(TRAILER):
        raise ValueError("Nested module signatures")
    sig = tmp / "signature.der"
    sig.write_bytes(data[end - size:end])
    # No CA chain here. Only the pinned kernel certificate may identify the signer.
    sp.run(["openssl", "cms", "-verify", "-binary", "-inform", "DER", "-in", sig,
            "-content", "/dev/stdin", "-nointern", "-certfile", public_pem,
            "-noverify", "-out", "/dev/null"], input=payload, check=True, stderr=sp.PIPE)
    return sha256(payload).hexdigest()


def sign_all(out, dest, image, modules):
    key = out / "certs/signing_key.pem"
    cert = out / "certs/signing_key.x509"
    der = image_cert(image, (out / "System.map").read_text())
    if cert.read_bytes() != der:
        raise ValueError("Kbuild signing cert does not match Image")
    (dest / "certs").mkdir()
    (dest / "certs/signing_key.x509").write_bytes(der)
    print("Image module certificate SHA-256:", sha256(der).hexdigest())
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        tmp = Path(folder)
        pub = tmp / "signer.pem"
        sp.run(["openssl", "x509", "-inform", "DER", "-in", cert, "-out", pub], check=True)
        for mod, rel in modules:
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            if mod.read_bytes().endswith(TRAILER):
                raise ValueError(f"Expected raw Kbuild output, found a signature on {mod}")
            sp.run(["llvm-strip", "--strip-debug", "-o", target, mod], check=True)
            stripped = sha256(target.read_bytes()).hexdigest()
            sp.run([out / "scripts/sign-file", "sha256", key, cert, target], check=True)
            if check_cms(target.read_bytes(), pub, tmp) != stripped:
                raise ValueError(f"Signed content mismatch: {rel}")
