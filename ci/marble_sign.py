"""Sign copies only. Verify each detached CMS using the certificate in Image."""
from hashlib import sha256
from pathlib import Path
import struct
import subprocess as sp
import tempfile

TRAILER = b"~Module signature appended~\n"


def image_cert(image, system_map, expected_der):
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
    extracted = image[start:start + size]
    der_len = len(expected_der)
    pad_len = len(extracted) - der_len
    # system_certificates.S pads the single module cert to an 8-byte boundary.
    # Never strip trailing zeroes from a DER signature.
    if not der_len or not 0 <= pad_len < 8 or (pad_len and (start + size) % 8):
        raise ValueError(f"Unexpected certificate size: DER={der_len}, slot={size}")
    if extracted[:der_len] != expected_der or extracted[der_len:] != b"\x00" * pad_len:
        raise ValueError("Image certificate mismatch or non-zero padding")
    print(f"Image certificate: DER={der_len}, pad={pad_len}, SHA256={sha256(expected_der).hexdigest()}")
    return extracted[:der_len]


def check_signer(out, image, *, initial=False):
    key = out / "certs/signing_key.pem"
    cert = out / "certs/signing_key.x509"
    der = image_cert(image, (out / "System.map").read_text(), cert.read_bytes())
    public = sp.check_output(["openssl", "x509", "-inform", "DER", "-in", cert, "-pubkey", "-noout"])
    if public != sp.check_output(["openssl", "pkey", "-in", key, "-pubout"], stdin=sp.DEVNULL):
        raise ValueError("Signing key does not match the Image certificate")
    # Runner-local only. Never publish the private key or its digest.
    stamp = out / ".marble-signer"
    st = key.stat()
    identity = f"{sha256(der).hexdigest()} {st.st_ino} {st.st_mtime_ns} {st.st_ctime_ns}"
    if initial:
        with stamp.open("x") as fp:
            fp.write(identity)
    elif stamp.read_text() != identity:
        raise ValueError("Signing identity changed during external module build")
    return der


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
    der = check_signer(out, image)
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
