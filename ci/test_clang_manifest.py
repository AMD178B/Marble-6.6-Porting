import io
from pathlib import Path
import tarfile
import tempfile
import unittest
from clang_manifest import manifest


class Archive(unittest.TestCase):
    def test_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.tar.gz"

            def digest(mtime, mode=0o755, content=b"clang"):
                with tarfile.open(path, "w:gz") as archive:
                    entry = tarfile.TarInfo("bin/clang")
                    entry.mode, entry.mtime, entry.size = mode, mtime, len(content)
                    archive.addfile(entry, io.BytesIO(content))
                return manifest(path)

            self.assertEqual(digest(1), digest(2))
            self.assertNotEqual(digest(1), digest(1, mode=0o644))
            self.assertNotEqual(digest(1), digest(1, content=b"other"))
