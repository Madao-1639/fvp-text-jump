"""Run without game resources. Optionally pass real fixture directories via FVP_HCB_DIRS."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import script_layout as layout


class ScriptChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sample.hcb"
        self.raw = (16).to_bytes(4, "little") + bytes(range(20))
        self.sha = hashlib.sha256(self.raw).hexdigest()
        self.path.write_bytes(self.raw)
        spans = tuple((a, b, hashlib.sha256(self.raw[a:b]).hexdigest())
                      for a, b in [(4, 7), (9, 12), (16, 24)])
        profiles = patch.dict(layout.LAYOUTS, {self.path.name: spans})
        profiles.start()
        self.addCleanup(profiles.stop)

    def check(self, name=None):
        layout.require_script(self.path, name or self.path.name, self.sha)

    def test_exact_or_layout(self):
        self.check("original.hcb")
        self.path.write_bytes(self.raw[:8] + b"x" + self.raw[9:])
        self.check()
        with self.assertRaisesRegex(ValueError, "原版脚本"):
            self.check("original.hcb")

    def test_section_diagnostics(self):
        for offset, reason in zip([0, 4, 10, 23], ["代码段边界", *layout.SECTIONS]):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                changed = bytearray(self.raw)
                changed[offset] ^= 1
                self.path.write_bytes(changed)
                self.check()

    def test_missing_and_short(self):
        for size, reason in [(2, "文件头"), (23, "元数据不完整")]:
            self.path.write_bytes(self.raw[:size])
            with self.assertRaisesRegex(ValueError, reason):
                self.check()
        self.path.unlink()
        with self.assertRaisesRegex(ValueError, "缺少文件"):
            self.check()


class Profiles(unittest.TestCase):
    def test_history_addresses(self):
        sites = {
            ".Hoshimemo_HD.hcb": (0x805cc, 0x808e5),
            ".HoshimemoEH_HD.hcb": (0x8614d, 0x86466),
            ".iroseka.hcb": (0x69162, 0x6947b),
            ".irohika.hcb": (0x7976a, 0x79a83),
            ".akaseka.hcb": (0x79fb8, 0x7a2d1),
            "WhiteEternity.hcb": (0x9f6c8, 0x9f9e1),
            "AstralAirFinale.hcb": (0xbd8bf, 0xbdbd8),
        }
        self.assertEqual(sites.keys(), layout.LAYOUTS.keys())
        for name, (row, click) in sites.items():
            dialogue, history, metadata = layout.LAYOUTS[name]
            self.assertTrue(4 <= dialogue[0] < dialogue[1] <= history[0] <= row
                            < click < history[1] <= metadata[0] < metadata[1], name)

    @unittest.skipUnless(os.getenv("FVP_HCB_DIRS"), "local game samples optional")
    def test_real_layouts(self):
        folders = [Path(p) for p in os.environ["FVP_HCB_DIRS"].split(os.pathsep)]
        for name in layout.LAYOUTS:
            with self.subTest(name=name):
                path = next(folder / name for folder in folders if (folder / name).is_file())
                # Force fallback even on an exact known file.
                layout.require_script(path, name, "")


if __name__ == "__main__":
    unittest.main()
