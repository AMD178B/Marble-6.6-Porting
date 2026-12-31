#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check the new TLB counter against the old arm64 BTF layout and exported symbols."""
import argparse
import re
import subprocess
from pathlib import Path

def layout(output):
    dump = subprocess.check_output(["pahole", "-F", "btf", "-C", "mm_struct",
                                    output / "vmlinux"], text=True)
    size = int(re.search(r"/\* size: (\d+),", dump)[1])
    fields = {m[1]: (int(m[2]), int(m[3])) for m in re.finditer(
        r"\b(\w+)(?:\[\])?;\s*/\*\s*(\d+)\s+(\d+)\s*\*/", dump)}
    return size, fields

def exports(output):
    return {s[1]: (s[0], *s[3:]) for line in (output / "Module.symvers").read_text().splitlines()
            if len(s := line.split()) >= 4 and s[2] == "vmlinux"}

def check(old, new):
    size, base = layout(old)
    length, candidate = layout(new)
    if size != length or not {"tlb_flush_pending", "tlb_flush_batched", "uprobes_state",
                              "cpu_bitmap", "android_kabi_reserved1"}.issubset(base):
        raise ValueError("Unexpected mm_struct")
    slot, capacity = base.pop("android_kabi_reserved1")
    field, width = candidate["tlb_flush_batch_flushed"]
    if field != slot or width != 4 or width > capacity:
        raise ValueError("Second generation counter outside the old KABI slot")
    moved = sorted(k for k, v in base.items() if candidate.get(k) != v)
    if moved:
        raise ValueError(f"Layout changed: {moved}")
    symbols = exports(old)
    if not symbols or symbols != exports(new):
        raise ValueError("Exported vmlinux contract changed")
    print(f"mm_struct={size} common={len(base)} pending={base['tlb_flush_batched'][0]} "
          f"flushed={field} uprobes={base['uprobes_state'][0]} exports={len(symbols)}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    check(args.baseline, args.candidate)
