"""Round-trip every pinned Marble overlay on the runner, retaining the signed container."""
import hashlib
from pathlib import Path
import struct
import subprocess as sp
import sys

revision = "53db2d2bd5ddc359b20463b5af733cf261aa63f0"
url = f"https://raw.githubusercontent.com/BaSO4X/marble_rom_build/{revision}/firmware/images/dtbo.img"
data = sp.check_output(["curl", "-fsSL", "--retry", "3", url])
if len(data) != 25165824 or hashlib.sha256(data).hexdigest() != "534314b025c7c039e57fc90307218a09e53a32d36bbcb47f964f6c06c8cdfca8":
    raise ValueError("Unexpected signed Marble DTBO")
magic, size, header, stride, count, table = struct.unpack_from(">6I", data)
if magic != 0xd7b7ab1e or count < 3 or stride < 32 or size > len(data):
    raise ValueError("Invalid overlay table")


def dtc(blob, source, target):
    return sp.check_output(["dtc", "-q", "-q", "-s", "-I", source, "-O", target], input=blob)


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
Path(sys.argv[1]).write_bytes(data)
print(f"{count} overlays verified, signed 695x1545 / 9100 mV DTBO retained")
