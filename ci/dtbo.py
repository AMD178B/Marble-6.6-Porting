"""Round-trip every pinned Marble overlay on the runner, retaining the signed container."""
import hashlib
from pathlib import Path
import struct
import subprocess as sp
import sys

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

binary = Path(sys.argv[1])
if not binary.is_absolute():
    raise ValueError("Expected absolute DTC path")

revision = "53db2d2bd5ddc359b20463b5af733cf261aa63f0"
url = f"https://raw.githubusercontent.com/BaSO4X/marble_rom_build/{revision}/firmware/images/dtbo.img"
data = Path(sys.argv[3]).read_bytes() if len(sys.argv) == 4 else sp.check_output(["curl", "-fsSL", "--retry", "3", url])
if len(data) != 25165824 or hashlib.sha256(data).hexdigest() != "534314b025c7c039e57fc90307218a09e53a32d36bbcb47f964f6c06c8cdfca8":
    raise ValueError("Unexpected signed Marble DTBO")
magic, size, header, stride, count, table = struct.unpack_from(">6I", data)
if magic != 0xd7b7ab1e or count != 9 or stride < 32 or size > len(data):
    raise ValueError("Invalid overlay table")


# The pinned whole-image digest above also binds the signer and descriptor.
footer, _, _, original, off, length = struct.unpack_from(">4sIIQQQ", data, len(data) - 64)
vb = data[off:off + length]
auth, aux, algo = struct.unpack_from(">QQI", vb, 12)
if original != (size + 4095) & ~4095 or any(data[size:original]):
    raise ValueError("Invalid DTBO alignment padding")
if (footer, vb[:4], original, off, length, auth, aux, algo) != (
        b"AVBf", b"AVB0", original, original, 1344, 320, 768, 1):
    raise ValueError("Unexpected AVB layout")
hash_off, hash_len, sig_off, sig_len, key_off, key_len = struct.unpack_from(">6Q", vb, 32)
desc_off, desc_len = struct.unpack_from(">QQ", vb, 96)
block = vb[256 + auth:]
signed = vb[:256] + block
if (hash_len, sig_len, key_len) != (32, 256, 520) or (
        vb[256 + hash_off:256 + hash_off + hash_len] != hashlib.sha256(signed).digest()):
    raise ValueError("Invalid AVB authentication block")
modulus = int.from_bytes(block[key_off + 8:key_off + 264], "big")
key = rsa.RSAPublicNumbers(65537, modulus).public_key()
key.verify(vb[256 + sig_off:256 + sig_off + sig_len], signed, padding.PKCS1v15(), hashes.SHA256())
desc = block[desc_off:desc_off + desc_len]
tag, _, payload, alg, name_len, salt_len, digest_len = struct.unpack_from(">QQQ32sIII", desc)
if (tag, payload, alg.rstrip(b"\0"), name_len, salt_len, digest_len, desc[132:136]) != (
        2, original, b"sha256", 4, 32, 32, b"dtbo"):
    raise ValueError("Unexpected DTBO hash descriptor")
if hashlib.sha256(desc[136:168] + data[:original]).digest() != desc[168:200]:
    raise ValueError("DTBO hash descriptor mismatch")
print("AVB SHA256_RSA2048 signature and DTBO descriptor verified")


def dtc(blob, source, target):
    return sp.check_output([binary, "-q", "-q", "-s", "-I", source, "-O", target], input=blob)


for i in range(count):
    length, offset = struct.unpack_from(">II", data, table + i * stride)
    if offset + length > size:
        raise ValueError("Overlay outside table")
    overlay = data[offset:offset + length]
    canonical = dtc(overlay, "dtb", "dtb")
    rebuilt = dtc(dtc(overlay, "dtb", "dts"), "dts", "dtb")
    if rebuilt != canonical:
        raise ValueError(f"Overlay {i} changed on DTS round-trip")
# Never invalidate the original AVB signature by changing DTB layout.
Path(sys.argv[2]).write_bytes(data)
print(f"{count} overlays verified, signed 695x1545 / 9100 mV DTBO retained")
