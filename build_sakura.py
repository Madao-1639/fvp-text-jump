"""Build the delta from the supported local HCB. Python is only needed to rebuild."""
import hashlib
import json
import struct
from ring import emit_occupancy

ORIGINAL = "946877dd0ed8fbf318ba5c73d20afd46b9dcdc200aa7e8edc610c437cc1c789b"
CHINESE_V020 = "43f032bc6eb64aa85d105302690af516b8c2a514ee766d57f0215c755447fb1a"
RING = 64
BASE = 600
# Unreferenced variables in this specific HCB. The first three are slot-local.
SERIAL, HISTORY, PENDING = 1830, 1810, 1832
NEEDS_CAPTURE, EXIT_CAPTURE = 1833, 1775
ROLLBACK_SLOT = 1776
GENERATION = 3530
MARKS = (2098, 2099, 2101)
CAPTURE_AT_EXIT, RESTORE_AT_EXIT = 1, 2
CAPTURE_DURING_SKIP, RESTORE_DURING_SKIP = 3, 4


def build(src):
    original_hash = hashlib.sha256(src).hexdigest()
    if original_hash not in (ORIGINAL, CHINESE_V020):
        raise ValueError("Unsupported Sakura.hcb")
    end = struct.unpack_from("<I", src)[0]
    code = bytearray()
    labels, fixups, edits = {}, [], []

    def label(name):
        labels[name] = end + len(code)

    def branch(op, target):
        code.append(op)
        if not isinstance(target, int):
            fixups.append((len(code), target))
            target = 0
        code.extend(struct.pack("<I", target))

    def word(op, value):
        code.extend(struct.pack("<BH", op, value))

    def small(value):
        code.extend((12, value))

    def get(var): word(15, var)
    def put(var): word(21, var)
    def system(num): word(3, num)

    def clear(var):
        code.append(8)
        put(var)

    def increment(var):
        get(var)
        code.append(8)  # nil
        code.append(34)  # eq
        branch(7, ("increment", var))
        small(0)
        put(var)
        label(("increment", var))
        get(var)
        small(1)
        code.append(26)
        put(var)

    def remainder():
        small(RING)
        code.append(30)

    def slot(var):
        get(var)
        remainder()
        word(11, BASE)
        code.append(26)

    def reserve_table(var):
        # FVP loses earlier entries when a table grows past its allocated size.
        # An extra sentinel element reserves the complete ring on first use.
        small(RING)
        word(17, var)
        branch(7, ("reserve", var))
        branch(6, ("ready", var))
        label(("reserve", var))
        small(RING)
        small(1)
        word(23, var)
        label(("ready", var))

    def hook(pos, old, target, op=6):
        original = bytes.fromhex(old)
        assert len(original) == 5 and src[pos:pos+5] == original
        edits.append((pos, bytes((op,)) + struct.pack("<I", labels[target])))

    label("start")
    clear(PENDING)
    clear(NEEDS_CAPTURE)
    clear(ROLLBACK_SLOT)
    code.extend(src[0x4cf38:0x4cf3d])
    branch(6, 0x4cf3d)
    hook(0x4cf38, "0f ed 00 16 00", "start")

    # HistorySet(nil, nil) advances the native history. Revisions to the
    # current row reuse its position until the game starts another row.
    label("advance")
    code.extend((8, 8))
    system(26)
    code.append(9)
    put(1829)
    branch(6, 0x4d5a9)
    hook(0x4d5a4, "08 08 03 1a 00", "advance")

    label("row")
    code.extend((1, 0, 0))
    reserve_table(HISTORY)
    get(SERIAL)
    code.extend((8, 34))
    get(1829)
    code.append(33)
    branch(7, "same_row")
    increment(SERIAL)
    code.append(8)
    put(1829)
    label("same_row")
    get(SERIAL)
    remainder()
    code.append(8)
    word(23, HISTORY)
    code.append(9)
    put(NEEDS_CAPTURE)
    small(2)
    get(293)
    system(26)
    code.append(4)
    for site in (0x4d06d, 0x4d1fe):
        # Replace the entire 8-byte sequence; return via a jump, so the
        # extra frame never appears in a saved game.
        label(site)
        branch(2, "row")
        branch(6, site + 8)
        hook(site, "0c 02 0f 25 01", site)

    # Allocate a ring slot when the engine is about to create its snapshot.
    # History edits alone must not age out working checkpoints.
    label("prepare")
    get(NEEDS_CAPTURE)
    branch(7, "native_prepare")
    code.append(8)
    put(NEEDS_CAPTURE)
    increment(GENERATION)
    get(GENERATION)
    small(0)
    branch(2, "mark")
    get(GENERATION)
    put(PENDING)
    get(SERIAL)
    remainder()
    get(GENERATION)
    word(23, HISTORY)
    label("native_prepare")
    code.extend(src[0x37a9a:0x37a9f])
    branch(6, 0x37a9f)
    hook(0x37a9a, "0b f6 00 0c 00", "prepare")

    # Use the native save call before the skip branch can yield to the UI.
    # The same native return address also serves the normal wait and cleanup.
    label("held_input")
    get(NEEDS_CAPTURE)
    branch(7, 0x4d7d4)
    small(CAPTURE_DURING_SKIP)
    put(EXIT_CAPTURE)
    branch(6, 0x4da3e)
    hook(0x4d7cc, "06 d4 d7 04 00", "held_input")

    # Keep the fallback for other paths that never reach the waiting loop.
    label("before_cleanup")
    get(NEEDS_CAPTURE)
    branch(7, "native_cleanup")
    small(CAPTURE_AT_EXIT)
    put(EXIT_CAPTURE)
    branch(6, 0x4da3e)
    label("native_cleanup")
    branch(2, 0x4de8c)
    branch(6, 0x4de82)
    hook(0x4de7d, "02 8c de 04 00", "before_cleanup")

    # ThreadNext reports a restore before native graphics and input setup.
    label("after_snapshot")
    branch(7, "capture")
    get(EXIT_CAPTURE)
    branch(7, 0x37ac1)
    get(EXIT_CAPTURE)
    small(CAPTURE_DURING_SKIP)
    code.append(34)
    branch(7, "restore_at_exit")
    small(RESTORE_DURING_SKIP)
    put(EXIT_CAPTURE)
    branch(6, 0x37ac1)
    label("restore_at_exit")
    small(RESTORE_AT_EXIT)
    put(EXIT_CAPTURE)
    branch(6, 0x37ac1)
    hook(0x37abc, "07 c6 7a 03 00", "after_snapshot")

    label("capture")
    get(PENDING)
    branch(7, 0x37ac6)
    slot(PENDING)
    system(96)  # SaveWrite
    system(133)  # flush the queued write before a subsequent capture
    get(PENDING)
    small(1)
    branch(2, "mark")
    code.append(8)
    put(PENDING)
    branch(6, 0x37ac6)

    label("after_input_checkpoint")
    get(EXIT_CAPTURE)
    branch(7, "native_wait")
    get(EXIT_CAPTURE)
    small(CAPTURE_DURING_SKIP)
    code.append(34)
    branch(7, "after_early_capture")
    clear(EXIT_CAPTURE)
    branch(6, 0x4d7d4)
    label("after_early_capture")
    get(EXIT_CAPTURE)
    small(CAPTURE_AT_EXIT)
    code.append(34)
    branch(7, "after_restore")
    clear(EXIT_CAPTURE)
    branch(6, "native_cleanup")
    label("after_restore")
    # A loaded shortcut checkpoint should display the selected line and
    # wait for the reader rather than immediately advancing under skip.
    get(EXIT_CAPTURE)
    small(RESTORE_DURING_SKIP)
    code.append(34)
    clear(EXIT_CAPTURE)
    clear(PENDING)
    clear(126)
    clear(123)
    clear(0x7ac)  # native fast-forward toggle
    code.extend((8, 22, 17))  # discard the saved held-input flag
    system(9)  # ControlPulse
    branch(7, "restore_wait")
    branch(6, 0x4d7d4)
    label("restore_wait")
    branch(6, 0x4d8a8)
    label("native_wait")
    code.extend((8, 22, 18))
    branch(6, 0x4da64)
    hook(0x4da57, "08 16 12 06 64", "after_input_checkpoint")
    edits.append((0x4da5c, b"\x04\x04\x04"))

    # This runs inside the native history-row activation handler. Locals
    # 0..2 belong to that handler; only use them on the consumed click.
    label("activate")
    system(29)  # cursor x in logical 1280x720 coordinates
    code.append(20)
    word(11, 640)
    code.append(37)  # >=
    branch(7, "voice")
    get(1316)
    small(1)
    code.append(27)
    word(17, 1327)
    word(17, 1324)  # history index displayed by the selected row
    code.extend((22, 0))
    code.extend((16, 0, 22, 1))  # HistoryGet(1, 0) is the newest line
    code.extend((16, 1))
    small(RING)
    code.append(38)  # <
    branch(7, "unavailable")
    get(SERIAL)
    code.extend((16, 1, 36))  # serial > distance
    branch(7, "unavailable")
    get(SERIAL)
    code.extend((16, 1, 27))
    remainder()
    word(17, HISTORY)
    code.extend((22, 2, 16, 2))
    branch(7, "unavailable")
    # A generation belongs to a ring slot until 64 more have been allocated.
    # The counter is global and continues across branches and process restarts.
    get(GENERATION)
    code.extend((16, 2, 27, 22, 1, 16, 1))
    small(0)
    code.append(37)
    branch(7, "unavailable")
    code.extend((16, 1))
    small(RING)
    code.append(38)
    branch(7, "unavailable")
    code.extend((16, 2, 8))
    branch(2, "mark")
    code.append(20)
    small(1)
    code.append(34)
    branch(7, "unavailable")
    code.extend((16, 2))
    remainder()
    word(11, BASE)
    code.extend((26, 22, 2))  # local 2 now holds the physical slot
    small(1)
    code.extend((16, 2, 8))
    system(95)  # SaveData(1, slot, nil): exists
    code.append(20)
    branch(7, "unavailable")
    small(1)
    code.extend((16, 0))
    system(25)
    code.append(20)
    small(6)
    code.extend((16, 2, 8))
    system(95)  # native preview text
    code.extend((20, 34))
    branch(7, "unavailable")
    code.extend((16, 2))
    put(ROLLBACK_SLOT)
    word(11, 9999)  # return through the native history teardown
    code.append(5)

    label("close_history")
    get(ROLLBACK_SLOT)
    word(11, BASE)
    code.append(37)
    branch(7, 0x8ac46)
    get(ROLLBACK_SLOT)
    word(11, BASE + RING - 1)
    code.append(39)
    branch(7, 0x8ac46)
    get(ROLLBACK_SLOT)
    clear(ROLLBACK_SLOT)
    system(40)  # Load
    system(133)  # let the engine finish loading before the caller continues
    branch(6, 0x8ac46)
    hook(0x8abf4, "06 46 ac 08 00", "close_history")

    label("unavailable")
    small(5)
    code.extend((8, 8))
    branch(2, 0x54712)  # same feedback as an unavailable native load slot
    branch(6, 0x8b252)
    label("voice")
    code.extend(src[0x8b231:0x8b236])
    branch(6, 0x8b236)
    hook(0x8b231, "0f 24 05 0c 01", "activate")

    emit_occupancy(code, label, branch, word, small, remainder, MARKS, 24)

    for offset, target in fixups:
        struct.pack_into("<I", code, offset, labels[target])
    result = bytearray(src[:end] + code + src[end:])
    edits.append((0, struct.pack("<I", end + len(code))))
    for offset, replacement in edits:
        result[offset:offset+len(replacement)] = replacement
    return dict(original=original_hash, patched=hashlib.sha256(result).hexdigest(),
                boundary=end, extra=code.hex(),
                edits=[[pos, data.hex()] for pos, data in edits]), result
