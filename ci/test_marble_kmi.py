import unittest
from marble_kmi import compare


class Contract(unittest.TestCase):
    def setUp(self):
        self.source = dict(used={"f": ["0x12345678", "EXPORT_SYMBOL", "NS"]},
                           module_exports=["driver"], certificate="source",
                           vermagic="6.6.x", dtbo="dt")
        self.target = dict(kernel=dict(self.source["used"]), certificate="other",
                           forced=False, vermagic="6.6.x", dtbo="dt")

    def test_independent_keys(self):
        result = compare(self.target, self.source)
        self.assertEqual(result["kmi"], "STATIC_MATCH")
        self.assertFalse(result["same_certificate"])
        self.assertEqual(result["cross_load"], "UNTESTED")
        self.assertEqual(result["runtime_policy"], "REVIEW_REQUIRED")

    def test_matching_key_cannot_mask_breakage(self):
        for kernel in ({}, {"f": ["0x00000000", "EXPORT_SYMBOL", "NS"]},
                       {"f": ["0x12345678", "EXPORT_SYMBOL_GPL", "NS"]},
                       {"f": ["0x12345678", "EXPORT_SYMBOL", "NEW"]},
                       dict(self.target["kernel"], driver=["0x11111111", "EXPORT_SYMBOL"])):
            with self.subTest(kernel=kernel):
                target = dict(self.target, certificate="source", kernel=kernel)
                self.assertEqual(compare(target, self.source)["kmi"], "BLOCKED")

    def test_release_only(self):
        from marble_kmi import EXPECTED
        target = dict(self.target, vermagic=EXPECTED)
        vm = EXPECTED.replace("-4k-marble-r1", "-android15-8-g123456789abc")
        self.assertEqual(compare(target, dict(self.source, vermagic=vm))["kmi"], "STATIC_MATCH")
        tagged = vm.replace("abc ", "abc-4k ")
        self.assertEqual(compare(target, dict(self.source, vermagic=tagged))["kmi"], "STATIC_MATCH")
        for bad in (vm + " extra", vm.replace("modversions", ""), vm.replace("-8-", "-9-"),
                    tagged.replace("-4k", "-16k"), tagged.replace("-4k", "-4k-4k")):
            self.assertEqual(compare(target, dict(self.source, vermagic=bad))["kmi"], "BLOCKED")

    def test_platform_mismatch(self):
        for key in ("dtbo", "vermagic"):
            target = dict(self.target, **{key: "different"})
            self.assertEqual(compare(target, self.source)["reasons"], [key])


if __name__ == "__main__":
    unittest.main()
