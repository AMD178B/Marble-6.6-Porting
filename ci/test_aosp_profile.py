import os
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

select = runpy.run_path(str(Path(__file__).with_name("marble-build.py")))["selected_profile"]


class Profiles(unittest.TestCase):
    def test_defaults(self):
        for variant in ("rootless", "nova"):
            with patch.dict(os.environ, VARIANT=variant, clear=True):
                self.assertEqual(select(), "HYPERT_" + variant.upper())

    def test_explicit(self):
        for variant in ("rootless", "nova", "invalid"):
            for profile in ("HYPERT_ROOTLESS", "HYPERT_NOVA", "AOSP_ROOTLESS", "AOSP_NOVA"):
                with patch.dict(os.environ, VARIANT=variant, MARBLE_PROFILE=profile):
                    if variant in ("rootless", "nova") and profile in (
                            "HYPERT_" + variant.upper(), "AOSP_ROOTLESS" if variant == "rootless" else ""):
                        self.assertEqual(select(), profile)
                    else:
                        with self.assertRaises(ValueError):
                            select()
