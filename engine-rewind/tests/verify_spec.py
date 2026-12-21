"""Optional integration tests across three independent builds. No game is launched."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "hoshimemo-engine-rewind"
sys.path.insert(0, str(ENGINE))
import script_layout
from rewind_layout import resolve
from rewind_spec import check_ordinary
from test_script_layout import relocate


def check_player(player, side, script, descriptor, strategy, ignored, original):
    env = os.environ.copy()
    env.pop("FAVORITE_HD_REWIND_DESCRIPTOR", None)
    if descriptor is not None:
        side.write_text(json.dumps(descriptor, separators=(",", ":")), encoding="ascii")
        env["FAVORITE_HD_REWIND_DESCRIPTOR"] = str(side)
    run = subprocess.run([player, "--rewind-plan"], env=env, input=script, capture_output=True,
                         check=True, timeout=20)
    lines = run.stdout.splitlines()
    plan = json.loads(lines[0])
    assert plan["original"] == original
    assert (plan["strategy"], len(lines) > 1) == (strategy, ignored)


def compare(player, side, writer, raw, patched, desc, filename=None):
    plain = writer.describe_plain(raw)
    assert desc["schema"] == "rfvp-rewind/3" and desc["kind"] == "hcb"
    assert plain["script_regions"] == desc["script_regions"]
    original = hashlib.sha256(raw).hexdigest()
    if filename:
        ranges = script_layout.LAYOUTS[filename]
        layout = resolve(raw, filename, ranges)
        assert check_ordinary(plain, raw, filename, layout.anchors) == desc["game"]
        assert script_layout.script_rewind(desc, patched, filename, ranges, desc["hash"])
        moved, _, _ = relocate(raw, ranges, layout)
        revised = writer.describe_plain(moved)
        anchors = resolve(moved, filename, ranges).anchors
        assert check_ordinary(revised, moved, filename, anchors) == desc["game"]
        check_player(player, side, moved, revised, "plain", False, hashlib.sha256(moved).hexdigest())
    else:
        declaration = json.loads((ROOT/"steam-plugin/rewind.json").read_bytes())
        assert declaration["script_regions"] == plain["script_regions"]
        check_player(player, side, raw, declaration, "plain", False, original)
    v2 = {k: v for k, v in desc.items() if k not in ("game", "script_version", "script_regions", "kind")}
    v2["schema"] = "rfvp-rewind/2"
    v1 = {k: v2[k] for k in ("hash", "original", "size", "start", "length", "edits")}
    v1["schema"] = "rfvp-rewind/1"
    for script, md, route, reject in (
            (raw, plain, "plain", False), (raw, desc, "plain", True),
            (patched, plain, "dynamic", True), (patched, None, "dynamic", False),
            (patched, v1, "metadata", False), (patched, v2, "metadata", False),
            (patched, desc, "metadata", False)):
        check_player(player, side, script, md, route, reject, original)
    for script, md, route in ((raw, plain, "plain"), (patched, desc, "dynamic")):
        for path in ("game", "script_version", "script_regions.file", "script_regions.regions.dialogue.sha256",
                     "script_regions.regions.history.start", "script_regions.regions.metadata.end"):
            bad = copy.deepcopy(md)
            field = bad
            for key in path.split(".")[:-1]:
                field = field[key]
            field[path.split(".")[-1]] = "invalid"
            check_player(player, side, script, bad, route, True, original)
    print(desc["game"], "ordinary, legacy, v1/v2/v3 and mismatches OK", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("hcb_repo", type=Path)
    parser.add_argument("player", type=Path)
    parser.add_argument("samples", type=Path, nargs="+")
    parser.add_argument("--rfvp-repo", type=Path, help="Also check the RFVP catalog and specification")
    parser.add_argument("--steam", nargs=2, type=Path, metavar=("ORDINARY", "PATCHED"))
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions to run tests")
    for name in ("rewind-games.json", "rewind_spec.py"):
        assert (ENGINE/name).read_text("utf8") == (args.hcb_repo/name).read_text("utf8"), name
    for name in ("rewind-v3.md", "rewind-v3.schema.json"):
        local = (ROOT.parent/"docs"/name).read_text("utf8")
        assert local == (args.hcb_repo/"docs"/name).read_text("utf8"), name
        if args.rfvp_repo:
            assert local == (args.rfvp_repo/"docs/technical"/name).read_text("utf8"), name
    if args.rfvp_repo:
        catalog = args.rfvp_repo/"engine/crates/rfvp/src/rewind-games.json"
        assert catalog.read_text("utf8") == (ENGINE/catalog.name).read_text("utf8"), catalog
    sys.path.insert(0, str(args.hcb_repo.resolve()))
    import build_hd
    import rewind_map
    games = (*build_hd.GAMES, *build_hd.FHD_GAMES, build_hd.IROHIKA_HD, build_hd.AKASEKA_HD)
    with tempfile.TemporaryDirectory() as temp:
        side = Path(temp)/"test.rfvp-rewind.json"
        for game in games:
            filename = game["script"]
            path = next(p/filename for p in args.samples if (p/filename).is_file())
            raw = path.read_bytes()
            profile, patched = build_hd.build(raw, game)
            compare(args.player, side, rewind_map, raw, patched, profile["rfvp_rewind"], filename)
        if args.steam:
            raw, patched = (p.read_bytes() for p in args.steam)
            compare(args.player, side, rewind_map, raw, patched, rewind_map.describe(raw, patched))


if __name__ == "__main__":
    main()
