"""Check overlapping vendor patch series against an assembled module tree."""
from pathlib import Path
import hashlib
import subprocess
import sys
import tempfile

patches = Path(__file__).resolve().parents[1] / "patches/stability/modules"
series = sorted(patches.glob("*.patch"))
sources = Path(sys.argv[1])
with tempfile.TemporaryDirectory() as scratch:
    root = Path(scratch)
    paths = set()
    for patch in series:
        for line in patch.read_text().splitlines():
            if line.startswith("+++ b/"):
                name = Path(line[6:])
                if name.is_absolute() or ".." in name.parts:
                    raise ValueError(name)
                paths.add(name)
                (root / name).parent.mkdir(exist_ok=True, parents=True)
                (root / name).write_bytes((sources / name).read_bytes())
    if not paths or len(series) < 10:
        raise ValueError("Incomplete patch series")
    for patch in reversed(series):
        subprocess.run(["git", "apply", "-R", patch], cwd=root, check=True)
    for patch in series:
        subprocess.run(["git", "apply", "--whitespace=error-all", patch], cwd=root, check=True)
    for name in sorted(paths):
        if (root / name).read_bytes() != (sources / name).read_bytes():
            raise ValueError(name)
        print(hashlib.sha256((root / name).read_bytes()).hexdigest(), name)
    print(len(series), "patches replayed", len(paths), "files matched")
