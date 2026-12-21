"""rfvp-rewind/3. Only public instruction coordinates and SHA-256 digests."""
import hashlib
import json
from pathlib import Path
import re
import struct


SCHEMA = "rfvp-rewind/3"
MAX_MAP = 16384
TOKEN = re.compile(r"[A-Za-z0-9._+-]{1,64}")
CATALOG = json.loads(Path(__file__).with_name("rewind-games.json").read_bytes())


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def identity(raw, original):
    """Identify the ordinary script independently of the descriptor and filename."""
    if len(raw) < 16:
        return None
    table, = struct.unpack_from("<I", raw)
    if not 4 <= table <= len(raw) - 12:
        return None
    for game in CATALOG:
        end = table + game["metadata_size"]
        if end > len(raw):
            continue
        if "original" in game:
            if game["original"] == original:
                return game
        elif digest(raw[table+4:end]) == game["metadata_sha256"]:
            return game
    return None


def regions(raw, game, row, first_hit, click):
    """Madao script_regions convention. Bounds refer to the ordinary HCB."""
    table, = struct.unpack_from("<I", raw)
    start = row - game["dialogue_prefix"]
    stop = start + game["dialogue_size"]
    log = first_hit - 0x353
    end = click + 0x91
    footer = table + game["metadata_size"]
    if not (4 <= start < row < stop <= log < first_hit < click < end <= table < footer <= len(raw)):
        raise ValueError("Invalid script region boundaries")

    def span(lo, hi):
        return dict(start=f"0x{lo:X}", end=f"0x{hi:X}", sha256=digest(raw[lo:hi]))

    return dict(file=game["file"], algorithm="sha256", regions=dict(
        dialogue=span(start, stop), history=span(log, end), metadata=span(table, footer)))


def fields(raw, game, original, anchors):
    return dict(game=game["game"], script_version="sha256-" + original[:16],
                script_regions=regions(raw, game, *anchors))


def check_ordinary(data, raw, filename, anchors):
    original = digest(raw)
    game = identity(raw, original)
    if not game or game["file"] != filename:
        raise ValueError("Wrong script family")
    expected = dict(schema=SCHEMA, kind="plain", hash=original, original=original, size=len(raw),
                    start=0, length=0, edits=[], targets=[], **fields(raw, game, original, anchors))
    impl = data.get("implementation")
    if not isinstance(impl, dict) or not all(
            isinstance(impl.get(k), str) and TOKEN.fullmatch(impl[k]) for k in ("id", "version")):
        raise ValueError("Invalid implementation")
    if any(type(data.get(k)) is not type(v) or data[k] != v for k, v in expected.items()):
        raise ValueError("Unverified ordinary script descriptor")
    if "native_sha256" in data or "block_sha256" in data:
        raise ValueError("Unexpected hook data")
    return game["game"]


def load_file(path):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("Duplicate descriptor key")
        return obj

    if not path.is_file() or path.is_symlink():
        raise ValueError("Expected a regular file")
    with path.open("rb") as f:
        raw = f.read(MAX_MAP+1)
    if len(raw) > MAX_MAP:
        raise ValueError("Oversized descriptor")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    if not isinstance(data, dict):
        raise ValueError("Expected an object")
    return data
