# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the precise CDC index update without changing the original template."""
import unittest
from makezip import acm_aliases


class AcmTest(unittest.TestCase):
    anchor = b"alias usb:v1A86p55D3d*dc*dsc*dp*ic*isc*ip*in* cdc_acm\n"
    aliases = (b"usb:v1A86p55D4d*dc*dsc*dp*ic*isc*ip*in*",
               b"usb:v1A86p55DEd*dc*dsc*dp*ic02isc*ip*in*")
    module = b"".join(b"alias=" + dev + b"\0" for dev in aliases)

    def test_order(self):
        index = b"# header\n" + self.anchor + b"# end\n"
        new = acm_aliases(index, self.module)
        additions = b"".join(b"alias " + dev + b" cdc_acm\n" for dev in self.aliases)
        self.assertEqual(new, index.replace(self.anchor, self.anchor + additions))
        with self.assertRaises(ValueError):
            acm_aliases(new, self.module)

    def test_wrong_inputs(self):
        for index, module in ((b"", self.module), (self.anchor * 2, self.module),
                              (self.anchor, self.module[:-1]), (self.anchor, b"")):
            with self.subTest(index=index, module=module), self.assertRaises(ValueError):
                acm_aliases(index, module)


if __name__ == "__main__":
    unittest.main()
