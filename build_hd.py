"""Build the local Chinese FVP history patches. Run without arguments."""

import hashlib
import struct
from ring import emit_occupancy

BASE = 600
RING = 32
GAMES = (
    dict(folder="星空のメモリア_HD", script=".Hoshimemo_HD.hcb",
         project="星空のメモリア HD",
         sha="224ecf63f635d3229de0022ce880932fd034f20cb7985960ee68a9a38d7edc5c",
         start=0x4F43E, row=(0x4F531, 0x4F6C2), advance=0x4FA28, save=0x37829,
         skip=0x4FC67, resumed=0x4FCA4, wait=0x4FD48,
         activate=0x808F6, close_history=0x802B9, select_vars=(976, 987, 984),
         feedback=0x56616, late_resume=0x4FE89,
         local=1490, history=1459, settled=1460, persistent=(3062, 2590, 2591, 2598, 1615),
         ring=64, bank_width=24, cursor_mid=960),
    dict(folder="星空のメモリアEH_HD", script=".HoshimemoEH_HD.hcb",
         project="星空のメモリアEH HD",
         sha="a83f9c38cb69613835b21a0e08393db7a3114f60be4961fd09dafb95d90f44aa",
         start=0x548B8, row=(0x549AB, 0x54B3C), advance=0x54EA2, save=0x424F3,
         skip=0x550E1, resumed=0x5511E, wait=0x551C2,
         activate=0x86477, close_history=0x85E3A, select_vars=(977, 988, 985),
         feedback=0x5BA99, late_resume=0x55303,
         local=1492, history=1461, settled=1462, persistent=(3445, 3011, 3012, 3013, 1617),
         ring=64, bank_width=24, cursor_mid=960),
    dict(folder="五彩斑斓的世界HD", script=".iroseka.hcb", exe="iroseka_HD",
         project="いろとりどりのセカイ HD",
         sha="baf7bee965c1bf88a2a4f1a595fa9b66300049a37a1c17835809d1f853869de5",
         start=0x3A303, row=(0x3A3F6, 0x3A587), advance=0x3A8ED, save=0x23C05,
         skip=0x3AB33, resumed=0x3AB70, wait=0x3AC14,
         activate=0x6948C, close_history=0x68E4F, select_vars=(918, 929, 926),
         feedback=0x415AE, late_resume=0x3AD55,
         local=1431, history=1412, settled=1413, persistent=(3015, 1571, 1573, 1607, 1553),
         ring=64, bank_width=24, wait_time=232, voice=280, skip_mode=124,
         cursor_mid=960),
)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def build(src, game):
    if digest(src) != game["sha"]:
        raise ValueError("Unsupported Chinese script: " + game["script"])

    serial, _, pending, current_checkpoint, needs_capture = range(game["local"], game["local"] + 5)
    history = game["history"]
    settled = game["settled"]
    generation, *marks, pause_request = game["persistent"]
    ring = game.get("ring", RING)
    bank_width = game.get("bank_width", 16)
    wait_time = game.get("wait_time", 228)
    voice = game.get("voice", 276)
    skip_mode = game.get("skip_mode", 119)
    capture = game["save"]
    activate = game["activate"]
    wait = game["wait"]
    trailer_padding = game.get("trailer_padding", 1)
    code = bytearray()
    labels, references, edits = {}, [], []

    def label(name):
        labels[name] = len(src) + trailer_padding + len(code)

    def emit(*values):
        code.extend(values)

    def word(op, value):
        code.extend(struct.pack("<BH", op, value))

    def branch(op, target):
        emit(op)
        if not isinstance(target, int):
            references.append((len(code), target))
            target = 0
        code.extend(struct.pack("<I", target))

    def jump(target): branch(6, target)
    def when_false(target): branch(7, target)
    def call(target): branch(2, target)
    def get(var): word(15, var)
    def put(var): word(21, var)
    def syscall(number): word(3, number)
    def small(value): emit(12, value)
    def get_local(index): emit(16, index)
    def put_local(index): emit(22, index)

    def clear(var):
        emit(8)
        put(var)

    def increment(var):
        get(var)
        emit(8, 34)
        when_false(("increment", var))
        small(0)
        put(var)
        label(("increment", var))
        get(var)
        small(1)
        emit(26)
        put(var)

    def remainder():
        small(ring)
        emit(30)

    def slot_number():
        remainder()
        word(11, BASE)
        emit(26)

    def hook(pos, current, target):
        expected = bytes.fromhex(current)
        if src[pos:pos + len(expected)] != expected:
            raise ValueError(f"Unexpected bytecode at 0x{pos:X}")
        edits.append((pos, b"\x06" + struct.pack("<I", labels[target]) + b"\x04" * (len(expected) - 5)))

    label("start")
    clear(pending)
    clear(needs_capture)
    clear(settled)
    get(wait_time)
    put_local(0)
    jump(game["start"] + 5)
    hook(game["start"], struct.pack("<BHBB", 15, wait_time, 22, 0).hex(), "start")

    label("advance")
    emit(8, 8)
    syscall(26)  # HistorySet(nil, nil)
    # The history list contains committed rows, and counts backward from the
    # latest one. Store the checkpoint only when its corresponding row commits.
    call("reserve_history")
    increment(serial)
    get(serial)
    remainder()
    get(current_checkpoint)
    word(23, history)
    clear(current_checkpoint)
    jump(game["advance"] + 5)
    hook(game["advance"], "08 08 03 1a 00", "advance")

    label("reserve_history")
    emit(1, 0, 0)
    # Preallocate the FVP table, which loses earlier entries on growth.
    small(ring)
    word(17, history)
    when_false("new_history")
    emit(4)
    label("new_history")
    small(ring)
    small(1)
    word(23, history)
    clear(serial)
    clear(current_checkpoint)
    emit(4)

    label("history_row")
    emit(1, 0, 0)
    call("reserve_history")
    small(1)
    put(needs_capture)
    small(2)
    get(voice)
    syscall(26)  # HistorySet(2, voice)
    emit(4)
    for site in game["row"]:
        label(site)
        call("history_row")
        jump(site + 8)
        hook(site, struct.pack("<BBBHBH", 12, 2, 15, voice, 3, 26).hex(), site)

    label("prepare")
    get(needs_capture)
    when_false("native_prepare")
    get(settled)
    when_false("early_prepare")
    clear(needs_capture)
    jump("capture_current")
    label("early_prepare")
    get(needs_capture)
    small(1)
    emit(34)
    when_false("native_prepare")
    small(2)
    put(needs_capture)
    label("capture_current")
    get(current_checkpoint)
    when_false("new_checkpoint")
    get(current_checkpoint)
    put(pending)
    jump("reserve_slot")
    label("new_checkpoint")
    call("reserve_history")
    increment(generation)
    get(generation)
    put(current_checkpoint)
    get(generation)
    put(pending)
    label("reserve_slot")
    get(pending)
    small(0)
    call("mark")
    label("native_prepare")
    word(11, 246)
    small(0)
    jump(capture + 8)
    hook(capture + 3, "0b f6 00 0c 00", "prepare")

    label("after_snapshot")
    when_false("write")
    clear(pending)
    jump(capture + 0x2A)  # native post-load repaint
    label("write")
    get(pending)
    when_false(capture + 0x2F)
    get(pending)
    slot_number()
    syscall(96)   # SaveWrite
    syscall(133)  # wait for the queued write
    get(pending)
    small(1)
    call("mark")
    clear(pending)
    jump(capture + 0x2F)
    hook(capture + 0x25, "07 " + struct.pack("<I", capture + 0x2F).hex(), "after_snapshot")

    # The held-input path can bypass the early snapshot and immediately skip
    # the wait loop. Enter the existing CALL so the saved return PC is native.
    site = game["skip"]
    label("held_input")
    get(needs_capture)
    when_false(site + 13)
    jump(site + 8)
    hook(site, "06 " + struct.pack("<I", site + 13).hex(), "held_input")

    # Refresh the early checkpoint from the same native wait path as ordinary
    # saves. Lines skipped before the wait still retain their early snapshot.
    label("enter_wait")
    emit(9)
    put(settled)
    wait_setup = src[wait:wait + 6]
    if wait_setup[:4] != bytes((8, 22, 15, 15)):
        raise ValueError(f"Unexpected dialogue wait setup at 0x{wait:X}")
    emit(*wait_setup)
    jump(wait + len(wait_setup))
    hook(wait, wait_setup.hex(), "enter_wait")

    label("finish_rollback")
    emit(1, 0, 0)
    clear(pause_request)
    clear(pending)
    clear(needs_capture)
    clear(skip_mode)
    syscall(9)  # ControlPulse
    emit(4)

    label("resume")
    get(pause_request)
    when_false("native_input")
    call("finish_rollback")
    jump(wait)
    label("native_input")
    syscall(34)  # InputGetState
    emit(20)
    small(1)
    jump(game["resumed"] + 6)
    hook(game["resumed"], "03 22 00 14 0c 01", "resume")

    late_resume = game["late_resume"]
    late_input = src[late_resume:late_resume + 6]
    if late_input[:5] != bytes((3, 133, 0, 20, 22)):
        raise ValueError(f"Unexpected late snapshot return at 0x{late_resume:X}")
    label("resume_late")
    get(pause_request)
    when_false("native_late_input")
    call("finish_rollback")
    label("native_late_input")
    emit(*late_input)
    jump(late_resume + len(late_input))
    hook(late_resume, late_input.hex(), "resume_late")

    label("activate")
    syscall(29)  # InputGetCursX in the game's logical coordinates
    emit(20)
    word(11, game.get("cursor_mid", 640))
    emit(37)
    when_false("voice")
    row, displayed_rows, ages = game["select_vars"]
    get(row)
    small(1)
    emit(27)
    word(17, displayed_rows)
    word(17, ages)
    put_local(0)
    get_local(0)
    small(0)
    emit(37)
    when_false("unavailable")
    get_local(0)
    small(ring)
    emit(38)
    when_false("unavailable")
    small(ring)
    word(17, history)
    when_false("unavailable")
    get_local(0)
    put_local(1)
    # The original Windows engine exposes the current uncommitted message at
    # age zero. The committed-row table starts one place later on that screen.
    get(current_checkpoint)
    when_false("committed_row")
    get_local(0)
    small(0)
    emit(34)
    when_false("older_row")
    get(current_checkpoint)
    put_local(2)
    jump("check_slot")
    label("older_row")
    get_local(0)
    small(1)
    emit(27)
    put_local(1)
    label("committed_row")
    get(serial)
    get_local(1)
    emit(36)
    when_false("unavailable")
    get(serial)
    get_local(1)
    emit(27)
    remainder()
    word(17, history)
    put_local(2)
    label("check_slot")
    get_local(2)
    when_false("unavailable")
    get(generation)
    get_local(2)
    emit(27)
    put_local(1)
    get_local(1)
    small(0)
    emit(37)
    when_false("unavailable")
    get_local(1)
    small(ring)
    emit(38)
    when_false("unavailable")
    get_local(2)
    emit(8)
    call("mark")
    emit(20)
    small(1)
    emit(34)
    when_false("unavailable")
    get_local(2)
    slot_number()
    put_local(2)
    small(1)
    get_local(2)
    emit(8)
    syscall(95)  # SaveData(1, slot, nil): exists
    emit(20)
    when_false("unavailable")
    small(1)
    get_local(0)
    syscall(25)  # HistoryGet(1, row): displayed text
    emit(20)
    put_local(0)
    get_local(0)
    when_false("unavailable")
    get_local(0)
    small(6)
    get_local(2)
    emit(8)
    syscall(95)  # SaveData(6, slot, nil): preview text
    emit(20, 34)
    when_false("unavailable")
    # The native activation callback returns 9999 when it closes the history.
    # Dispatch the load from its exit path, after the history UI has faded out.
    get_local(2)
    put(pause_request)
    word(11, 9999)
    emit(5)
    label("close_history")
    close_history = game["close_history"]
    if src[close_history] != 6 or src[close_history + 5] != 6:
        raise ValueError(f"Unexpected history exit at 0x{close_history:X}")
    exit_target, = struct.unpack_from("<I", src, close_history + 1)
    get(pause_request)
    when_false(exit_target)
    label("release_click")
    syscall(34)  # InputGetState
    emit(20)
    small(1)
    emit(31)
    when_false("load_target")
    syscall(133)  # ThreadNext
    jump("release_click")
    label("load_target")
    get(pause_request)
    emit(9)
    put(pause_request)
    syscall(40)  # Load
    syscall(133)
    clear(pause_request)  # only reached if the load did not replace this VM
    jump(exit_target)
    hook(close_history, src[close_history:close_history + 5].hex(), "close_history")
    label("unavailable")
    small(5)
    emit(8, 8)
    call(game["feedback"])
    jump(activate + 0x21)
    label("voice")
    get(row)
    small(1)
    jump(activate + 5)
    hook(activate, "0f " + struct.pack("<H", row).hex() + " 0c 01", "activate")

    emit_occupancy(code, label, branch, word, small, remainder, marks, bank_width)

    for offset, target in references:
        struct.pack_into("<I", code, offset, labels[target])

    # The Chinese scripts already use absolute jumps into a trailer after
    # the native footer. Append at EOF so those translation targets stay put.
    extra = bytes(trailer_padding) + code
    patched = bytearray(src + extra)
    for offset, value in edits:
        patched[offset:offset + len(value)] = value
    delta = dict(script=game["script"], project=game["project"],
                 original=digest(src), patched=digest(patched),
                 size=len(src), extra=extra.hex(), slots=[BASE, BASE + ring - 1],
                 edits=[[pos, value.hex()] for pos, value in edits])
    if "exe" in game:
        delta["exe"] = game["exe"]
    return delta, patched
