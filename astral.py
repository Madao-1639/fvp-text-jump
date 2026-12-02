"""Prepare the verified AstralAir FHD port and its local sprite files."""

import re
import struct
from pathlib import PurePosixPath, PureWindowsPath

from direct import require, safe_path


SCRIPT = "WhiteEternity-CN.chb"
LAUNCHER = "WhiteEternity_FHD-CN.exe"
ENGINE = "WhiteEternity_FHD"
SPRITE_ARCHIVE = "graph_bs.bin"
SPRITES = "graph_bs"
PROJECT = "\u30a2\u30b9\u30c8\u30e9\u30a8\u30a2\u306e\u767d\u304d\u6c38\u9060 FHD"
FINALE_SCRIPT = "AstralAir_FHD_Finale-CN.chb"
FINALE_ENGINE = "AstralAir_FHD_Finale"
LOADER = "FVPLoaderGui.exe"
LOADER_DLL = "xmoe_fvp.dll"
LOADER_SIGNATURE = b"STmoeSTmoechu>_<"
LOADER_FLAGS = b"\x00\x00\x01"
HUOHUA_ARCHIVES = {
    SCRIPT: (378_777_787, "628cde1f1e43c01f48b1218554f334c495eb27d1d9afa89a5bfaf4fe0a6bf2c4"),
    FINALE_SCRIPT: (187_872_577, "71b18eec9642253548d485d49d9f1530b83835173bbd5e96da827bac7be4ee7e"),
}
HUOHUA_MAIN_SHA = "f4885f81165176e7b7103876e7c3af70be2223f6b216377e68497312e336b5c0"
ARCHIVE_SIZE = 11_192_246
ARCHIVE_SHA = "325e504852e2bc0f086c5d8e5f53403247a519dd20014c7f38e516752e1e44fc"
LAUNCHER_SHA = "9027caec239754bd3727662954a5976ef0140a870418a2e31214e2d2ecb00674"
UI_SCRIPT = "WhiteEternity.bch"
UI_LAUNCHER = "WhiteEternityCHS.exe"
UI_ENGINE = "WhiteEternity_FHD_CHS.exe"
UI_LAUNCH_FILES = (UI_LAUNCHER, UI_ENGINE, "FONTCHANGER.dll", "LoaderDll.dll", "LocaleEmulator.dll", "hook.ini", "snow.ttf")
UI_ARCHIVE_SIZE = 382_288_938
UI_ARCHIVE_SHA = "a8eb3642a6f2f2482b6940d8041740472b5be7509cc82cf484196cc9fbba3521"
SPRITE_LABELS = re.compile(rb"graph_bs/(CHR_[^\x00]{1,70})\x00")
# These routines match the known FHD script layout independently of text
# literals and code addresses.
NATIVE_ROUTINES = {
    447: "e663bcc3641aa5c502e385052e262921ad5ac3da548f6dd7b0a4c937aa78c6f1",
    676: "e903a3f317ab79c9c3b4358ceac3d0585ced15be0009a5176c5770f349fc864b",
    405: "ceab73b3393e0241b65cb6ec619e5d38096a5c5e9970aae74bef8a355ddbd15b",
    117: "bccd1bb9b44acb5fc363e497503a671127314044a44ad0fd481fd9940168c5e9",
}


def verify_native(path, profile):
    from auto import Hcb, shape

    require(4 < path.stat().st_size <= 12_000_000, "Unsupported AstralAir FHD base script size.")
    try:
        native = Hcb(path.read_bytes())
    except (IndexError, struct.error) as exc:
        raise ValueError("The AstralAir FHD base script is incomplete.") from exc
    expected = (1935, 2813) if profile["script"] == FINALE_SCRIPT else (1867, 2060)
    require((native.nonpersistent, native.persistent) == expected, "The Japanese HCB belongs to a different AstralAir FHD game.")
    matches = {len(fn) for fn in native.functions
               if len(fn) in NATIVE_ROUTINES and shape(fn) == NATIVE_ROUTINES[len(fn)]}
    require(matches == NATIVE_ROUTINES.keys(), "The Japanese HCB does not match the AstralAir FHD base layout.")


def valid_sprite_name(name):
    return (0 < len(name) <= 180 and name not in (".", "..") and not name.endswith((".", " "))
            and not any(ord(ch) < 32 or ch in '<>:"/\\|?*' for ch in name)
            and not PureWindowsPath(name).is_reserved())


def valid_ui_asset(name):
    path = PurePosixPath(name)
    return (name in (UI_SCRIPT, *UI_LAUNCH_FILES) or
            (len(path.parts) == 2 and path.parts[0] in ("graph", "movei") and valid_sprite_name(path.name)))


def loader_config(executable):
    encoded = str(executable).encode("utf-16-le")
    length = len(encoded) // 2
    require(0 < length < 260, "FVPLoader needs a game executable path shorter than 260 UTF-16 characters.")
    return LOADER_SIGNATURE + struct.pack("<I", length) + encoded + LOADER_FLAGS


def read_sprite_index(source, length, labels):
    header = source.read(8)
    require(len(header) == 8, "Incomplete FVP sprite archive.")
    count, name_size = struct.unpack("<II", header)
    data_start = 8 + count * 12 + name_size
    require(0 < count < 10_000 and 0 < name_size < 1_000_000 and data_start < length,
            "Unsupported FVP sprite archive header.")
    records = list(struct.iter_unpack("<III", source.read(count * 12)))
    names = source.read(name_size)
    entries, found, seen = [], set(), set()
    last = data_start
    for key, offset, size in sorted(records, key=lambda row: row[1]):
        stop = names.find(b"\0", key)
        require(stop > key and last <= offset and 4 <= size <= length - offset,
                "Invalid FVP sprite archive entry.")
        raw = names[key:stop]
        try:
            name = raw.decode("gbk")
        except UnicodeError:
            name = raw.decode("cp932")
        if name.lower().endswith(".hzc"):
            name = name[:-4]
        require(valid_sprite_name(name) and name.casefold() not in seen,
                "Invalid or duplicate FVP sprite file name.")
        seen.add(name.casefold())
        found.update(label for label in labels if raw.startswith(label))
        source.seek(offset)
        require(source.read(4) == b"hzc1", "Unsupported FVP sprite data.")
        entries.append((name, offset, size))
        last = offset + size
    require(found == labels, "The original sprite archive is missing characters required by the FHD port.")
    return entries


def extract_sprites(game, staging, script):
    archive = safe_path(game, SPRITE_ARCHIVE)
    require(archive.is_file(), f"The original game is missing {SPRITE_ARCHIVE}.")
    labels = set(SPRITE_LABELS.findall(script.read_bytes()))
    require(labels, "Missing AstralAir FHD sprite references.")
    destination = safe_path(staging, SPRITES)
    destination.mkdir()
    files = {}
    with archive.open("rb") as source:
        entries = read_sprite_index(source, archive.stat().st_size, labels)
        for name, offset, size in entries:
            target = safe_path(destination, name)
            source.seek(offset)
            with target.open("xb") as stream:
                remaining = size
                while remaining:
                    block = source.read(min(remaining, 1024 * 1024))
                    require(block, "The FVP sprite archive was truncated during extraction.")
                    stream.write(block)
                    remaining -= len(block)
            files[f"{SPRITES}/{name}"] = target
    return files
