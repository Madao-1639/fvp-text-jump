"""Run without game resources. Optionally pass real fixture directories via FVP_HCB_DIRS."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import script_layout as layout
import rewind_layout as native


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
    def test_layout_packet_and_string_boundaries(self):
        b = b"1234" + bytes((14, len(native.INPUT))) + native.INPUT + bytes(100)
        self.assertEqual(list(native.candidates(b, native.boundaries(b, len(b)-12), native.INPUT)), [])
        binding = native.Layout("dynamic", 2000, (400, 445, 490, 530, 570), 800, 23, 40, 52)
        self.assertEqual(native.PACKET.unpack(binding.packet()),
                         (1, 2000, 400, 445, 490, 530, 570, 800, 23, 40, 52))

    def test_optional_descriptor_boundaries(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)/"sample.hcb"
            side = source.with_name(source.name + ".rfvp-rewind.json")
            self.assertIsNone(layout.companion(source))
            for bad in (b'{"game":1,"game":2}', b'{"game":1}' + b" "*16384, b"[]", b"\xff"):
                side.write_bytes(bad)
                self.assertEqual(layout.companion(source), {})
                self.assertEqual(side.read_bytes(), bad)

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
                self.assertEqual(layout.require_script(path, name, "").route, "dynamic")
                raw = path.read_bytes()
                ranges = layout.LAYOUTS[name]
                dynamic = native.resolve(raw, name, ranges)
                self.assertEqual(dynamic.route, "dynamic")
                with patch.object(native, "detect", side_effect=ValueError("ambiguous")):
                    fixed = native.resolve(raw, name, ranges)
                    self.assertEqual(fixed.route, "fixed")
                    self.assertEqual(fixed.packet()[4:], dynamic.packet()[4:])

    @unittest.skipUnless(os.getenv("FVP_HCB_DIRS"), "local game samples optional")
    def test_relocated_hcb(self):
        folders = [Path(p) for p in os.environ["FVP_HCB_DIRS"].split(os.pathsep)]
        for name, ranges in layout.LAYOUTS.items():
            with self.subTest(name=name):
                path = next(folder/name for folder in folders if (folder/name).is_file())
                raw = path.read_bytes()
                original = native.resolve(raw, name, ranges)
                shifted, positions, variables = relocate(raw, ranges, original)
                resolved = native.resolve(shifted, name, ranges)
                self.assertEqual(resolved.route, "dynamic")
                self.assertEqual(resolved.hits, positions)
                self.assertEqual(resolved.click, original.click + 15)
                self.assertEqual((resolved.selected, resolved.slots, resolved.ages), variables)
                shifted[positions[2]+26] ^= 1
                with self.assertRaises(ValueError):
                    native.resolve(shifted, name, ranges)
                # A structurally plausible second click makes a relocated layout ambiguous.
                shifted[positions[2]+26] ^= 1
                end = native.u32(shifted, 0)
                shifted[end:end] = shifted[resolved.click:resolved.click+50] + bytes(16)
                native.U32.pack_into(shifted, 0, end+66)
                with self.assertRaises(ValueError):
                    native.resolve(shifted, name, ranges)


def relocate(raw, ranges, layout):
    """Synthetic movement in memory only. Do not inspect any string payload."""
    cut = native.u32(raw, 0)
    at = native.boundaries(raw, cut)
    insert = (ranges[0][0], ranges[1][0], layout.hits[1]+33)

    def move(pc):
        return pc + 5*sum(x <= pc for x in insert)

    out = bytearray(raw)
    for pc in reversed(insert):
        assert at[pc]
        out[pc:pc] = bytes((6,)) + native.U32.pack(move(pc))
    native.U32.pack_into(out, 0, move(cut))
    native.U32.pack_into(out, move(cut), move(native.u32(raw, cut)))
    # The test projection is never executed. Relocate code references and
    # remap the three LOG variables independently inside the verified region.
    values = (layout.globals-7, layout.globals-5, layout.globals-2)
    mapping = dict(zip((layout.selected, layout.slots, layout.ages), values))
    for pc in range(4, cut):
        if not at[pc]:
            continue
        if raw[pc] in (2, 6, 7):
            dest = native.u32(raw, pc+1)
            if dest < cut:
                native.U32.pack_into(out, move(pc)+1, move(dest))
        if ranges[1][0] <= pc < ranges[1][1] and raw[pc] in (15, 17, 21, 23):
            value = native.u16(raw, pc+1)
            if value in mapping:
                native.U16.pack_into(out, move(pc)+1, mapping[value])
    return out, tuple(move(pc) for pc in layout.hits), values


if __name__ == "__main__":
    unittest.main()
