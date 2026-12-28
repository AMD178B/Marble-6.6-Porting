from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rootless_release import configured_release


class RootlessPageTest(unittest.TestCase):
    def test_page_config(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "out").mkdir()
            config = root / "out/.config"
            suffix = "-android15-8-g123456789abc"
            with patch("rootless_release.release", return_value=suffix):
                for entry in ("", "# CONFIG_ARM64_4K_PAGES is not set", "CONFIG_ARM64_16K_PAGES=y"):
                    config.write_text(entry)
                    with self.assertRaises(ValueError):
                        configured_release(root)
                config.write_text("CONFIG_ARM64_4K_PAGES=y\n")
                self.assertEqual(configured_release(root), suffix + "-4k")
