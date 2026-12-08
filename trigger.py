"""Derive the history-row trigger from an HCB instead of hard-coding offsets.

The patch used to split the history screen by cursor position: clicking the
left half replayed that line's voice, clicking the right half jumped back. It
works for every game but it is not what a player expects, and it needs the
screen width.

This module replaces that trigger with "click the character portrait or the
megaphone icon to replay the voice, click anywhere else in the row to jump
back". Two things move:

``activate`` preamble
    The block the ``activate`` hook jumps into stops asking for the cursor
    position and asks a flag global instead, falling through into the existing
    verification chain when the flag is clear.
detection block
    A new block spliced in front of the native per-frame row handler. It runs
    every frame while the history screen is open, so the flag is already
    correct by the time a click reaches ``activate``.

Everything the new code addresses is looked up in the target script, so the
same rewrite applies to every game of the supported family:

===================  =======================================================
rows                 the ``g ROW`` / ``i8 1`` / ``le`` / ``g ROW`` / ``i8 N``
                     / ``ge`` guard that bounds the row slot code
row table            the ``push_global_table T`` that maps a row slot to the
                     primitive slot, i.e. the table the row icons index into
icon instance bases  ``push_i16 A`` fed by that table (``A + T[row]``), one
                     base per icon column
detection site       the native call that follows the row hit-test chain call
                     inside the history frame function
row slot global      the global the hit-test chain stores the row slot into;
                     writing ``row + 1`` there makes the native voice branch
                     pick the row the icon belongs to
===================  =======================================================

Usage from a build::

    layout = trigger.derive(raw, game["close_history"], game["activate"],
                            exclude=globals_already_claimed)
    extra, edits, detect_at = trigger.rewrite(extra, boundary, layout, edits)

Usage from a shell, to inspect one script::

    python trigger.py <script.hcb> --close-history 0x802B9 --activate 0x808F6
"""

import argparse
import struct
import sys

# operand width in bytes, indexed by opcode; 0x0E (pushstring) is variable
OPERAND = {0x00: 0, 0x01: 2, 0x02: 4, 0x03: 2, 0x04: 0, 0x05: 0, 0x06: 4,
           0x07: 4, 0x08: 0, 0x09: 0, 0x0A: 4, 0x0B: 2, 0x0C: 1, 0x0D: 4,
           0x0F: 2, 0x10: 1, 0x11: 2, 0x12: 1, 0x13: 0, 0x14: 0, 0x15: 2,
           0x16: 1, 0x17: 2, 0x18: 1, 0x19: 0, 0x1A: 0, 0x1B: 0, 0x1C: 0,
           0x1D: 0, 0x1E: 0, 0x1F: 0, 0x20: 0, 0x21: 0, 0x22: 0, 0x23: 0,
           0x24: 0, 0x25: 0, 0x26: 0, 0x27: 0}

O_INIT, O_CALL, O_SC = 0x01, 0x02, 0x03
O_JMP, O_JZ, O_NIL, O_TRUE = 0x06, 0x07, 0x08, 0x09
O_I16, O_I8, O_G = 0x0B, 0x0C, 0x0F
O_TEMP, O_GP, O_GTP, O_PGT = 0x14, 0x15, 0x11, 0x17
O_ADD, O_SUB, O_BIT = 0x1A, 0x1B, 0x1F
O_AND, O_EQ, O_LE, O_GE = 0x20, 0x22, 0x25, 0x27

PRIM_HIT = "PrimHit"
INPUT_GET_DOWN = "InputGetDown"
INPUT_GET_CURS_X = "InputGetCursX"
LEFT_CLICK_BIT = 2

# upstream ``activate`` preamble: syscall InputGetCursX ; push_return ;
# push_i16 <mid> ; le ; jz <voice> -- 3 + 1 + 3 + 1 + 5 bytes
PREAMBLE_LEN = 13


class TriggerError(ValueError):
    """The target script does not have the shape this rewrite expects."""


class Layout:
    """Everything the trigger rewrite addresses, resolved from one script."""

    def __init__(self, **fields):
        self.__dict__.update(fields)

    def __repr__(self):
        shown = []
        for key in ("rows", "row_global", "row_table", "icon_bases",
                    "detect_site", "row_sink", "flag"):
            value = getattr(self, key)
            if key.startswith("detect") and isinstance(value, int):
                value = hex(value)
            shown.append("%s=%s" % (key, value))
        return "Layout(%s)" % ", ".join(shown)


# ----------------------------------------------------------------------
# decoding
# ----------------------------------------------------------------------
def decode(data):
    """Linear scan of the code area, following the out-of-line string jumps.

    The Chinese scripts move their long literals behind the header and leave a
    ``jmp <trailer>`` behind. A plain linear scan runs into the stale string
    bytes there, so follow ``pushstring + jmp`` back into the code area, the
    same way the engine does. Returns ``({offset: (opcode, value, width)}, stray)``.
    """
    end, size = struct.unpack_from("<I", data, 0)[0], len(data)
    header = header_end(data, end)
    ops, cursor, stray = {}, 4, []
    while cursor < end:
        op = data[cursor]
        if op == 0x0E:
            width = 2 + data[cursor + 1] if cursor + 2 <= end else 0
        elif op in OPERAND:
            width = 1 + OPERAND[op]
        else:
            width = 0
        if width == 0 or cursor + width > end:
            stray.append(cursor)
            cursor += 1
            continue
        value = None if op == 0x0E else int.from_bytes(data[cursor + 1:cursor + width], "little")
        if op == O_JMP and header <= value < size:
            pulled = _trampoline(data, value, end)
            if pulled is not None:
                rows, back = pulled
                ops.update(rows)
                cursor = back
                continue
        ops[cursor] = (op, value, width)
        cursor += width
    return ops, stray


def header_end(data, end):
    """Offset of the first byte after the script header."""
    position = end + 4 + 6
    position += 1 + data[position]
    count = struct.unpack_from("<H", data, position)[0]
    position += 2
    for _ in range(count):
        position += 2 + data[position + 1]
    return position + 2


def _trampoline(data, target, end):
    """``pushstring`` then ``jmp`` back into the code area, or ``None``."""
    if target + 2 > len(data) or data[target] != 0x0E:
        return None
    width = 2 + data[target + 1]
    if target + width + 5 > len(data) or data[target + width] != O_JMP:
        return None
    back = struct.unpack_from("<I", data, target + width + 1)[0]
    if not 4 <= back < end:
        return None
    return ([(target, (0x0E, None, width)),
             (target + width, (O_JMP, back, 5))], back)


def syscalls(data):
    """Import table of the script, index -> name."""
    end = struct.unpack_from("<I", data, 0)[0]
    position = end + 4 + 6
    position += 1 + data[position]
    count = struct.unpack_from("<H", data, position)[0]
    position += 2
    names = []
    for _ in range(count):
        length = data[position + 1]
        names.append(data[position + 2:position + 2 + length].rstrip(b"\0").decode("ascii"))
        position += 2 + length
    return names


# ----------------------------------------------------------------------
# derivation
# ----------------------------------------------------------------------
def derive(raw, close_history, activate, imports=None, exclude=()):
    """Resolve the trigger rewrite addresses for one script.

    ``close_history`` is the ``jmp`` that leaves the history screen and
    ``activate`` the native click handler that opens the voice branch; both
    already belong to every game profile. ``exclude`` names globals the caller
    already claimed, so the flag cannot land on top of them. Everything else is
    looked up in the script.
    """
    ops, stray = decode(raw)
    end = struct.unpack_from("<I", raw, 0)[0]
    # The translated scripts carry a short non-instruction tail at the end of
    # the code area; anything else means the scan lost instruction alignment.
    if any(offset < end - 0x400 for offset in stray):
        raise TriggerError("stray bytes in the code area: %s"
                           % [hex(x) for x in stray[:8]])
    order = sorted(ops)
    bounds = _function_bounds(order, ops)
    names = imports if imports is not None else syscalls(raw)

    frame = _owner(bounds, activate)
    row_global, rows = _row_guard(order, ops, frame)
    row_table = _row_table(order, ops, frame)
    bases = _icon_bases(order, ops, frame, row_table)
    site, row_sink = _detect_site(order, ops, bounds, close_history,
                                  _index(names, PRIM_HIT))
    if row_sink != row_global:
        raise TriggerError("the hit-test chain writes g%d but the row guard reads g%d"
                           % (row_sink, row_global))
    flag = _free_globals(raw, ops, 1, exclude)[0]

    return Layout(order=order, ops=ops, bounds=bounds, stray=stray, rows=rows,
                  row_global=row_global, row_table=row_table,
                  icon_bases=tuple(bases), detect_site=site,
                  detect_call=ops[site][1], detect_resume=site + ops[site][2],
                  row_sink=row_sink, flag=flag,
                  prim_hit=_index(names, PRIM_HIT),
                  input_get_down=_index(names, INPUT_GET_DOWN),
                  input_get_curs_x=_index(names, INPUT_GET_CURS_X))


def _index(names, wanted):
    try:
        return names.index(wanted)
    except ValueError:
        raise TriggerError("the script has no %s import" % wanted)


def _function_bounds(order, ops):
    starts = [offset for offset in order if ops[offset][0] == O_INIT]
    ends = [starts[i + 1] if i + 1 < len(starts) else order[-1] + 1
            for i in range(len(starts))]
    return list(zip(starts, ends))


def _owner(bounds, offset):
    for low, high in bounds:
        if low <= offset < high:
            return low, high
    raise TriggerError("0x%X is not inside any function" % offset)


def _body(order, ops, function):
    return [offset for offset in order if function[0] <= offset < function[1]]


def _row_guard(order, ops, function):
    """``g ROW ; i8 1 ; le ; g ROW ; i8 N ; ge ; and ; jz`` -> (ROW, N)."""
    body = _body(order, ops, function)
    for i in range(len(body) - 7):
        window = [ops[offset] for offset in body[i:i + 8]]
        if (window[0][0] == O_G and window[1][0] == O_I8 and window[1][1] == 1
                and window[2][0] == O_LE
                and window[3][0] == O_G and window[3][1] == window[0][1]
                and window[4][0] == O_I8 and window[5][0] == O_GE
                and window[6][0] == O_AND and window[7][0] == O_JZ):
            return window[0][1], window[4][1]
    raise TriggerError("no row guard inside the function at 0x%X" % function[0])


def _row_table(order, ops, function):
    """``g ROW ; i8 1 ; sub ; push_global_table T`` -> T."""
    body = _body(order, ops, function)
    for i in range(len(body) - 4):
        window = [ops[offset] for offset in body[i:i + 5]]
        if (window[0][0] == O_G and window[1][0] == O_I8 and window[1][1] == 1
                and window[2][0] == O_SUB and window[3][0] == O_GTP):
            return window[3][1]
    raise TriggerError("no displayed-row table inside the function at 0x%X" % function[0])


def _icon_bases(order, ops, function, row_table):
    """``push_i16 A ; g ROW ; i8 1 ; sub ; table T ; add`` -> instance base A."""
    body = _body(order, ops, function)
    bases, seen = [], set()
    for i in range(len(body) - 6):
        window = [ops[offset] for offset in body[i:i + 6]]
        if (window[0][0] == O_I16 and window[1][0] == O_G
                and window[2][0] == O_I8 and window[2][1] == 1
                and window[3][0] == O_SUB and window[4][0] == O_GTP
                and window[4][1] == row_table and window[5][0] == O_ADD
                and window[0][1] not in seen):
            seen.add(window[0][1])
            bases.append(window[0][1])
    if not bases:
        raise TriggerError("no icon instance bases inside the function at 0x%X" % function[0])
    return bases


def _detect_site(order, ops, bounds, close_history, prim_hit):
    """Find the per-frame point just before the row hit test is consumed.

    The history frame calls a chain function that probes every row primitive and
    stores the hit row slot into a global. The call right after that, preceded by
    a ``push_true``, is the native row handler; jumping to the detection block
    from there keeps the frame's stack depth unchanged.
    """
    frame = _owner(bounds, close_history)
    for offset in _body(order, ops, frame):
        op, value, _ = ops[offset]
        if op != O_CALL:
            continue
        callee = _owner(bounds, value)
        if not any(ops[x][0] == O_SC and ops[x][1] == prim_hit
                   for x in _body(order, ops, callee)):
            continue
        position = order.index(offset)
        if position + 2 >= len(order):
            continue
        argument, site = order[position + 1], order[position + 2]
        if ops[argument][0] != O_TRUE or ops[site][0] != O_CALL:
            raise TriggerError("unexpected code after the row hit test at 0x%X" % offset)
        return site, _row_sink(order, ops, callee)
    raise TriggerError("no row hit-test chain inside the function at 0x%X" % close_history)


def _row_sink(order, ops, function):
    """Global that the hit-test chain stores the row slot code into."""
    for offset in _body(order, ops, function):
        op, value, _ = ops[offset]
        if op == O_GP:
            return value
    raise TriggerError("the hit-test chain at 0x%X writes no global" % function[0])


def _free_globals(raw, ops, wanted, exclude=()):
    """Unused globals below the persistent split, for frame-only state."""
    end = struct.unpack_from("<I", raw, 0)[0]
    persistent = struct.unpack_from("<H", raw, end + 4)[0]
    used = {value for op, value, _ in ops.values()
            if op in (O_G, O_GP, O_GTP, O_PGT) and value is not None}
    used |= set(exclude)
    free = [index for index in range(256, persistent) if index not in used]
    if len(free) < wanted:
        raise TriggerError("need %d unused globals below the persistent split, found %d"
                           % (wanted, len(free)))
    return free[:wanted]


# ----------------------------------------------------------------------
# bytecode for the two edits
# ----------------------------------------------------------------------
def _i8(value):
    return bytes((O_I8, value & 0xFF))


def _i16(value):
    return bytes((O_I16,)) + struct.pack("<H", value & 0xFFFF)


def _g(value):
    return bytes((O_G,)) + struct.pack("<H", value)


def _gp(value):
    return bytes((O_GP,)) + struct.pack("<H", value)


def _syscall(index):
    return bytes((O_SC,)) + struct.pack("<H", index)


def _call_to(address):
    return bytes((O_CALL,)) + struct.pack("<I", address)


def _jmp_to(address):
    return bytes((O_JMP,)) + struct.pack("<I", address)


def _jz_to(address):
    return bytes((O_JZ,)) + struct.pack("<I", address)


def detection_block(address, layout):
    """Emit the per-frame icon test.

    Entered with the native row handler's argument already on the stack (the
    ``push_true`` right before ``detect_site``), and leaves through that same
    call, so the frame sees exactly what it expects. For every row and icon
    column it stores ``row + 1`` into the row slot global and raises the flag
    when the icon is under the cursor; the first hit wins.
    """
    out = bytearray()
    out += bytes((O_NIL,)) + _gp(layout.flag)

    # a frame without a left click cannot hit anything
    out += _syscall(layout.input_get_down)
    out += bytes((O_TEMP,)) + _i8(LEFT_CLICK_BIT) + bytes((O_BIT,))
    skip = len(out)
    out += _jz_to(0)

    hits = []
    for row in range(layout.rows):
        for base in layout.icon_bases:
            out += _i16(base)
            out += _i8(row)
            out += bytes((O_GTP,)) + struct.pack("<H", layout.row_table)
            out += bytes((O_ADD, O_TRUE))
            out += _syscall(layout.prim_hit)
            out += bytes((O_TEMP, O_TRUE, O_EQ))
            miss = len(out)
            out += _jz_to(0)
            out += _i8(row + 1)
            out += _gp(layout.row_sink)
            out += bytes((O_TRUE,)) + _gp(layout.flag)
            hits.append(len(out))
            out += _jmp_to(0)
            struct.pack_into("<I", out, miss + 1, address + len(out))

    end = address + len(out)
    struct.pack_into("<I", out, skip + 1, end)
    for offset in hits:
        struct.pack_into("<I", out, offset + 1, end)

    out += _call_to(layout.detect_call)
    out += _jmp_to(layout.detect_resume)
    return bytes(out)


def rewrite(extra, boundary, layout, edits):
    """Swap the cursor trigger for the icon trigger.

    ``extra`` is the injected code as ``build_hd.build`` emitted it, ``boundary``
    the offset it was placed at, ``edits`` the hook list as ``(offset, hex)``.
    Returns ``(extra, edits, detect_at)`` ready for the diff to be emitted: the
    hook that used to sit on the row handler now points at the detection block.
    """
    block = bytearray(extra)

    noise = b"\x03" + struct.pack("<H", layout.input_get_curs_x)
    position = None
    cursor = 0
    while True:
        found = block.find(noise, cursor)
        if found < 0:
            break
        if (block[found + 3] == O_TEMP and block[found + 4] == O_I16
                and block[found + 7] == O_LE and block[found + 8] == O_JZ):
            if position is not None:
                raise TriggerError("the cursor preamble appears more than once")
            position = found
        cursor = found + 1
    if position is None:
        raise TriggerError("cannot find the cursor preamble in the injected code")

    preamble_at = boundary + position
    voice = struct.unpack_from("<I", block, position + 9)[0]
    if not boundary <= voice < boundary + len(block):
        raise TriggerError("the preamble jumps outside the injected code")

    # Same byte count as the preamble it replaces, so nothing after it moves.
    replacement = bytearray()
    replacement += _g(layout.flag)
    replacement += _jz_to(preamble_at + PREAMBLE_LEN)
    replacement += _jmp_to(voice)
    block[position:position + PREAMBLE_LEN] = replacement

    detect_at = boundary + len(block)
    block += detection_block(detect_at, layout)

    patched = [(offset, value) for offset, value in edits
               if offset != layout.detect_site]
    patched.append((layout.detect_site, _jmp_to(detect_at)))
    patched.sort(key=lambda row: row[0])
    return bytes(block), patched, detect_at


def check(raw, layout):
    """Structural sanity of a derived layout; returns a list of complaints."""
    problems = []
    if raw[layout.detect_site] != O_CALL:
        problems.append("detect site 0x%X is not a call" % layout.detect_site)
    if not 0 < layout.rows < 64:
        problems.append("implausible row count %d" % layout.rows)
    if not 0 < len(layout.icon_bases) <= 4:
        problems.append("implausible icon column count %d" % len(layout.icon_bases))
    if not 0 <= layout.row_table < 0x10000:
        problems.append("implausible row table %d" % layout.row_table)
    if layout.flag in (layout.row_sink, layout.row_table, layout.row_global):
        problems.append("flag global g%d collides with the row state" % layout.flag)
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("script", help="an .hcb/.chb script of the FVP HD family")
    parser.add_argument("--close-history", required=True, type=lambda x: int(x, 0),
                       help="offset of the jmp that leaves the history screen")
    parser.add_argument("--activate", required=True, type=lambda x: int(x, 0),
                       help="offset of the native history click handler")
    args = parser.parse_args(argv)
    raw = open(args.script, "rb").read()
    layout = derive(raw, args.close_history, args.activate)
    print(layout)
    problems = check(raw, layout)
    if problems:
        for problem in problems:
            print("  problem:", problem)
        return 1
    print("  detect call 0x%X -> resume 0x%X"
          % (layout.detect_call, layout.detect_resume))
    return 0


if __name__ == "__main__":
    sys.exit(main())
