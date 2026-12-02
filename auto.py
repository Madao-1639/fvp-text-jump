"""Recognize the verified FVP HD script family and emit an install profile."""

import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
import build_hd

HERE = Path(__file__).resolve().parent
SIGNATURES = HERE / "hd-signatures.json"
PROFILES = HERE / "profiles.json"
OPERAND_SIZE = {1: 2, 2: 4, 3: 2, 6: 4, 7: 4, 10: 4, 11: 2, 12: 1, 13: 4,
                15: 2, 16: 1, 17: 2, 18: 1, 21: 2, 22: 1, 23: 2, 24: 1}
GLOBALS = {15, 17, 21, 23}
SAVE_CALLS = {40, 93, 94, 95, 96}
SYSCALLS = {9: "ControlPulse", 25: "HistoryGet", 26: "HistorySet", 29: "InputGetCursX",
            34: "InputGetState", 40: "Load", 93: "SaveCreate", 94: "SaveThumbSize",
            95: "SaveData", 96: "SaveWrite", 109: "SysProjFolder", 133: "ThreadNext"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def u32(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


class Hcb:
    def __init__(self, data):
        self.data = data
        end = u32(data, 0)
        require(4 < end < len(data) - 13, "Invalid HCB code boundary.")
        self.end = end
        self.nonpersistent, self.persistent = struct.unpack_from("<HH", data, end + 4)
        require(0 < self.nonpersistent < 8192 and 0 < self.persistent < 8192,
                "Unsupported global layout.")
        pos = end + 11 + data[end + 10]
        count = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        require(count < 512, "Unsupported syscall table.")
        names = []
        for _ in range(count):
            length = data[pos + 1]
            names.append(data[pos + 2:pos + 1 + length].decode("ascii"))
            pos += 2 + length
        require(all(i < len(names) and names[i] == name for i, name in SYSCALLS.items()),
                "The HCB syscall table differs from the supported FVP HD family.")

        self.functions = []
        self.ops = {}
        self.used_globals = set()
        pc = 4
        while pc < end:
            require(len(self.ops) < 1_500_000, "The HCB is too large for this recognizer.")
            op = data[pc]
            require(1 <= op <= 39, f"Unknown opcode at 0x{pc:X}.")
            size = 1 + OPERAND_SIZE.get(op, 0)
            if op == 14:
                size = 2 + data[pc + 1]
            next_pc = pc + size
            require(next_pc <= end, "An instruction exceeds the HCB code boundary.")
            value = 0 if op == 14 else int.from_bytes(data[pc + 1:next_pc], "little")
            instruction = (pc, op, value, size)
            if op == 1:
                self.functions.append([])
            require(self.functions, "HCB function header is missing.")
            self.functions[-1].append(instruction)
            self.ops[pc] = instruction
            if op in GLOBALS:
                self.used_globals.add(value)
            pc = next_pc
        for pc, op, value, size in self.ops.values():
            if op in (2, 6, 7):
                require(value in self.ops, f"Invalid branch at 0x{pc:X}.")
                if op == 2:
                    require(self.ops[value][1] == 1, f"Invalid function call at 0x{pc:X}.")

    def owner(self, pc):
        return next(fn for fn in self.functions if fn[0][0] <= pc <= fn[-1][0])


def shape(function):
    """Preserve operations, constants, aliasing and the internal control flow."""
    local_addresses = {row[0]: i for i, row in enumerate(function)}
    globals_seen, targets_seen = {}, {}
    tokens = []
    for _, op, value, _ in function:
        if op in GLOBALS:
            value = globals_seen.setdefault(value, len(globals_seen))
        elif op in (2, 6, 7):
            if value in local_addresses:
                value = local_addresses[value]
            else:
                value = -1 - targets_seen.setdefault(value, len(targets_seen))
        tokens.append((op, value))
    return hashlib.sha256(repr(tokens).encode("ascii")).hexdigest()


def inline_layout(hcb):
    """Allow same-size non-ASCII literals, keeping addresses, project names and metadata."""
    normalized = bytearray(hcb.data)
    for function in hcb.functions:
        if any(op == 3 and arg == 109 for _, op, arg, _ in function):
            continue
        for pc, op, _, size in function:
            if op != 14:
                continue
            literal = hcb.data[pc + 2:pc + size]
            if literal.endswith(b"\0") and b"\0" not in literal[:-1] and not literal.isascii():
                normalized[pc + 2:pc + size - 1] = b"\0" * (size - 3)
    return hashlib.sha256(normalized).hexdigest()


def recognize_inline(directory, profiles):
    script = directory / profiles[0]["script"]
    require(4 < script.stat().st_size <= 12_000_000, "The HCB size is outside the supported range.")
    raw = script.read_bytes()
    signature = inline_layout(Hcb(raw))
    matches = [profile for profile in profiles if profile["inline_layout"] == signature]
    require(len(matches) == 1, "The HCB differs beyond supported same-size text changes.")
    profile, = matches
    boundary = profile["boundary"]
    patch = bytearray(raw[:boundary] + bytes.fromhex(profile["extra"]) + raw[boundary:])
    for offset, data in profile["edits"]:
        replacement = bytes.fromhex(data)
        patch[offset:offset + len(replacement)] = replacement
    return dict(profile, original=hashlib.sha256(raw).hexdigest(), patched=hashlib.sha256(patch).hexdigest(),
                previous=[], automatic=True)


def save_shapes(hcb):
    return sorted(shape(fn) for fn in hcb.functions
                  if any(op == 3 and arg in SAVE_CALLS for _, op, arg, _ in fn))


def rebuild_signatures():
    templates = []
    for game in build_hd.GAMES:
        native = HERE.parent / game["folder"] / game["script"].lstrip(".")
        hcb = Hcb(native.read_bytes())
        anchors = {key: game[key] for key in
                   ("start", "advance", "save", "skip", "resumed", "wait", "late_resume",
                    "activate", "close_history", "feedback")}
        for i, pc in enumerate(game["row"]):
            anchors[f"row{i}"] = pc
        roles = {}
        for name, pc in anchors.items():
            owner = hcb.owner(pc)
            index = next(i for i, instruction in enumerate(owner) if instruction[0] == pc)
            roles[name] = (shape(owner), index)
        templates.append(dict(anchors=roles, saves=save_shapes(hcb)))
    SIGNATURES.write_text(json.dumps(templates, indent=2), encoding="ascii")


def verify_translation(stock, translated):
    """Accept same-length string replacements and pure string trampolines."""
    native = stock.data
    require(len(translated) >= len(native) and translated[:4] == native[:4]
            and translated[stock.end:len(native)] == native[stock.end:],
            "The translated HCB changes the native footer or code boundary.")
    records = []
    for pc, op, _, size in stock.ops.values():
        old = native[pc:pc + size]
        new = translated[pc:pc + size]
        if old == new:
            continue
        require(op == 14, f"The translation modifies non-text bytecode at 0x{pc:X}.")
        if new[0] == 14:
            require(new[1] == old[1] and new[-1] == 0,
                    f"Inline translation changes the instruction size at 0x{pc:X}.")
            continue
        require(size >= 5 and new[0] == 6, f"Unknown translation edit at 0x{pc:X}.")
        target = u32(translated, pc + 1)
        require(len(native) < target < len(translated) - 2 and translated[target] == 14,
                f"Invalid translation trampoline at 0x{pc:X}.")
        string_end = target + 2 + translated[target + 1]
        end = string_end + 5
        require(end <= len(translated) + 1 and translated[string_end - 1:string_end + 1] == b"\0\x06"
                and int.from_bytes(translated[string_end + 1:end], "little") == pc + size,
                f"Unexpected translation return target at 0x{pc:X}.")
        records.append((target, end))
    if not records:
        require(len(translated) == len(native), "Unrecognized translated HCB trailer.")
        return 0
    require(translated[len(native)] == 0, "Missing translated trailer separator.")
    expected = len(native) + 1
    for start, stop in sorted(records):
        require(start == expected, "Overlapping or non-text entries in the translated HCB trailer.")
        expected = stop
    require(expected in (len(translated), len(translated) + 1), "Unrecognized data after the translated trailer.")
    return expected - len(translated)


def game_paths(directory):
    launcher = directory / "_StartGameZH.bat"
    require(launcher.is_file(), "Automatic mode requires the original _StartGameZH.bat entry point.")
    commands = launcher.read_text("ascii").splitlines()
    targets = [re.fullmatch(r'\s*"?FVPLoaderGui\.exe"?\s+"?([\w.-]+\.exe)"?\s*', line, re.I)
               for line in commands]
    targets = [m.group(1) for m in targets if m]
    require(len(targets) == 1, "Unable to select a unique FVPLoader executable.")
    exe = directory / targets[0]
    require(exe.is_file() and (directory / "FVPKernel.dll").is_file()
            and (directory / "FVPLoaderGui.exe").is_file(), "The game's FVPLoader files are missing.")
    cache = directory / "FVPLOG.ini"
    if cache.is_file():
        data = cache.read_bytes()
        require(data.startswith(b"STmoeSTmoechu>_<") and len(data) >= 20,
                "The FVPLoader cache format is unfamiliar.")
        width = u32(data, 16) * 2
        require(width <= len(data) - 20, "The FVPLoader cache is truncated.")
        saved_exe = Path(data[20:20 + width].decode("utf-16le"))
        require((directory / saved_exe).resolve() == exe.resolve(),
                "The cache points elsewhere. Select the actual game directory.")
    stems = {exe.stem, re.sub(r"_HD$", "", exe.stem, flags=re.I)}
    native = [directory / (stem + ".hcb") for stem in sorted(stems)]
    pairs = [(path, directory / ("." + path.name)) for path in native]
    pairs = [(a, b) for a, b in pairs if a.is_file() and b.is_file()]
    require(len(pairs) == 1, "Could not identify one native and translated HCB pair.")
    return exe, *pairs[0]


def cursor_mid(directory):
    with (directory / "graph.bin").open("rb") as archive:
        count, name_size = struct.unpack("<II", archive.read(8))
        require(0 < count < 100_000 and 0 < name_size < 8_000_000, "Unsupported graph archive.")
        records = list(struct.iter_unpack("<III", archive.read(count * 12)))
        names = archive.read(name_size)
        offsets = [offset for key, offset, size in records
                   if names[key:key + 8] == b"bl_mask\0" and size >= 28]
        require(len(offsets) == 1, "Unable to determine the history screen dimensions.")
        archive.seek(offsets[0])
        header = archive.read(28)
        require(header[12:16] == b"NVSG", "Unknown history background format.")
        width, height = struct.unpack_from("<HH", header, 20)
        require((width, height) in ((1280, 720), (1920, 1080)), "Unknown history screen size.")
        return width // 2


def recognize(directory):
    profiles = json.loads(PROFILES.read_text("ascii"))
    inline = [p for p in profiles if "inline_layout" in p
              and (directory / p["launcher"]).is_file() and (directory / p["script"]).is_file()]
    if inline and not (directory / "_StartGameZH.bat").is_file():
        require(len({p["script"] for p in inline}) == 1, "Multiple candidate HCB scripts found.")
        return recognize_inline(directory, inline)

    exe, original, overlay = game_paths(directory)
    require(0 < original.stat().st_size <= 12_000_000 and overlay.stat().st_size <= 16_000_000,
            "The HCB size is outside the supported range.")
    native = Hcb(original.read_bytes())
    translated = overlay.read_bytes()
    padding = verify_translation(native, translated)
    templates = json.loads(SIGNATURES.read_text("ascii"))
    wanted = {sig for template in templates for sig, _ in template["anchors"].values()}
    signatures = {sig: [] for sig in wanted}
    for function in native.functions:
        sig = shape(function)
        if sig in signatures:
            signatures[sig].append(function)
    saves = save_shapes(native)
    matched = [t for t in templates if t["saves"] == saves and
               all(len(signatures[sig]) == 1 for sig, _ in t["anchors"].values())]
    require(len(matched) == 1,
            "No unique match for the dialogue, history and save routines of the supported FVP HD family.")
    anchors = {name: signatures[sig][0][index][0] for name, (sig, index) in matched[0]["anchors"].items()}
    wait = native.owner(anchors["wait"])
    require(any(op == 2 and arg == anchors["start"] - 3 for _, op, arg, _ in wait)
            and sum(op == 2 and arg == anchors["save"] for _, op, arg, _ in wait) == 2,
            "The identified text and snapshot routines are not connected as expected.")

    # Global operands are explicit in this VM family. Select unused indices
    # from the volatile/persistent partitions in the original footer.
    free = set(range(256, native.nonpersistent)) - native.used_globals
    local = next((i for i in sorted(free) if all(v in free for v in range(i, i + 5))), None)
    persistent = [i for i in range(native.nonpersistent, native.nonpersistent + native.persistent)
                  if i not in native.used_globals]
    require(local is not None and len(free) >= 7 and len(persistent) >= 5,
            "Insufficient unused HCB globals.")
    history, settled = sorted(free - set(range(local, local + 5)))[:2]
    first_row = anchors.pop("row0")
    second_row = anchors.pop("row1")
    click = anchors["activate"]
    row, displayed_rows, voices = (native.ops[click + delta][2] for delta in (0, 6, 9))
    ages = voices - 1
    # The stock activation handler reads the voice table. The history
    # renderer uses the preceding table to track the age of each display slot.
    require(any((op, arg) == (23, ages) and [(o, v) for _, o, v, _ in fn[i-2:i]]
                == [(16, 0), (16, 1)]
                for fn in native.functions for i, (_, op, arg, _) in enumerate(fn)),
            "Unable to identify the history age table.")
    profile = dict(anchors, script=overlay.name, project=None, exe=exe.stem,
                   sha=hashlib.sha256(translated).hexdigest(), row=(first_row, second_row),
                   local=local, history=history, settled=settled, persistent=tuple(persistent[-5:]),
                   ring=64, bank_width=24,
                   wait_time=native.ops[anchors["start"]][2], voice=native.ops[first_row + 2][2],
                   skip_mode=native.ops[anchors["resumed"] + 7][2],
                   select_vars=(row, displayed_rows, ages),
                   cursor_mid=cursor_mid(directory), trailer_padding=padding)
    manifest, _ = build_hd.build(translated, profile)
    manifest.update(title=directory.name, launcher="_StartGameZH.bat",
                    process_names=[exe.stem, "FVPLoaderGui"], legacy_backup="script.original",
                    legacy_last_slot=599, previous=[], automatic=True)
    return manifest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", nargs="?", type=Path)
    parser.add_argument("--rebuild-signatures", action="store_true")
    args = parser.parse_args()
    if args.rebuild_signatures:
        rebuild_signatures()
        return
    if args.directory is None:
        parser.error("specify a game directory")
    try:
        print(json.dumps(recognize(args.directory.resolve()), ensure_ascii=True))
    except (ValueError, OSError, struct.error, IndexError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
