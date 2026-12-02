"""Rebuild the package manifest from the supported local original scripts."""

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True

import build_hd
import build_sakura
from auto import Hcb, inline_layout, verify_translation

PACKAGE = Path(__file__).resolve().parent
WORKSPACE = PACKAGE.parent
SAKURA = dict(folder="さくら、もゆ。", script="Sakura.hcb",
              project="さくら、もゆ。", exe="SakuraChs")
TITLES = ("樱花萌放", "星空的记忆 HD", "星空的记忆 Eternal Heart HD", "五彩斑斓的世界 HD",
          "星辰恋曲的白色永恒 FHD", "星辰恋曲的白色永恒 Finale FHD",
          "五彩斑斓的曙光 HD", "映入红瞳的世界 HD")
GAMES = (SAKURA, *build_hd.GAMES, *build_hd.FHD_GAMES, build_hd.IROHIKA_HD, build_hd.AKASEKA_HD)
PREVIOUS = (
    (
        "6fceefbbbb77db0ba0dd17da326e5e9980de3ed342952eaaf830f905ea849ff4",
        "0b2ac816c8917e6adda61150566928b3d49a990b4727ff314601c78ac38a9b32",
        "abd49f350af887c0a4e48e9d7698923e41c36d812d9e7a237e4b1bafe48e10a4",
        "549e2d380e394e6d8c43b26e19fad253524a0fcb57b8be87b932296cf5700f48",
    ),
    ("26c145a890c827ac8428443a22750e47ed5cd66cacd2cb5ee33753757664c843",
     "05452aa7adf600c9338a9d68e82ea31f6de0a573739e9fd1dcfb7e1aca34b65d",
     "27a3676ce99b8869b303795ad2188e94e05452c490b87c6fd8fe0e7aa97fbf73",
     "117adc59e7d24da7e07586659235d7ee7ab3026daf33cd02031f139f9b645975"),
    ("9c575d9b9d6b18010a1cd978db7430ead1c5bb69c5d3af23940dda84eb1552de",
     "ff1ad9808ee24a8438258b77055db812f37f1e3fcda8255b241b9f59d0e6d6b3",
     "3826132b89ab6a94ddade781cb4d32324b66e4a6e161899739d3e2f337502480",
     "7ce534ab0c860f0478f15272464738bc4f25a36f1a91d53e1b7b3efa88521adf"),
    ("7eadb2d775a46bce9a4f08fa6a96f1009f1adfc4d1de8682f58da0b88429a11a",
     "1f2a7b5299c463a27f9bf001e621deffe7cf9be8de0d1b2e30cbb5e5852aa050",
     "f15b537d4bc33e39f52e3ab75440dd25c903a3f2be741906cf459180aa63f2a6"),
)


def original_script(directory, filename, legacy):
    for path in (directory / (filename + ".fvp-jump.original"), legacy / "script.original",
                 legacy / (filename + ".original"), directory / filename):
        if path.is_file():
            return path.read_bytes()
    raise FileNotFoundError(directory / filename)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, default=WORKSPACE)
    parser.add_argument("--sakura-v020-hcb", type=Path, help="Rebuild the Sakura v0.2.0 variant from this HCB.")
    parser.add_argument("--hd-translation-dir", type=Path, help="Rebuild direct-install variants from the extracted HD 2.2 archive.")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--fhd-only", action="store_true",
                        help="Rebuild the two AstralAir FHD profiles using the existing manifest.")
    selection.add_argument("--only", nargs="+", choices=tuple(game["script"] for game in GAMES),
                           help="Rebuild only these HCB profiles using the existing manifest.")
    args = parser.parse_args()
    output = PACKAGE / "profiles.json"
    existing = json.loads(output.read_text("ascii")) if output.is_file() else []
    baseline = {game["script"]: game.get("sha", build_sakura.ORIGINAL) for game in GAMES}
    variants = {p["original"]: p for p in existing if p["original"] != baseline[p["script"]]}
    selected = args.only
    if args.fhd_only:
        selected = [game["script"] for game in build_hd.FHD_GAMES]
    manifest = {}
    if selected:
        manifest = {p["script"]: p for p in existing if p["original"] not in variants}
    for index, (game, title) in enumerate(zip(GAMES, TITLES)):
        script = game["script"]
        if selected and script not in selected:
            continue
        inline_fhd = game in build_hd.FHD_GAMES
        directory = args.workspace / game["folder"]
        legacy = directory / "文本跳转补丁"
        raw = original_script(directory, script, legacy)
        if index == 0:
            delta, _ = build_sakura.build(raw)
            if delta["original"] != build_sakura.ORIGINAL:
                raise ValueError("Use the original Sakura baseline here and pass v0.2.0 with --sakura-v020-hcb.")
            delta["slots"] = [600, 663]
            delta["inline_layout"] = inline_layout(Hcb(raw))
        else:
            delta, _ = build_hd.build(raw, game)
        exe = game.get("exe", script.lstrip(".").removesuffix(".hcb"))
        launcher = game.get("launcher", "SakuraChs.exe" if index == 0 else "_StartGameZH.bat")
        if index == 0:
            processes = ["Sakura", "SakuraChs", "launch"]
        elif inline_fhd:
            processes = [exe, Path(launcher).stem]
        else:
            processes = [exe, "FVPLoaderGui"]
        earlier = PREVIOUS[index] if index < len(PREVIOUS) else game.get("previous", ())
        last_slot = game.get("legacy_last_slot", 599 if inline_fhd else (663 if index == 3 else 631))
        delta.update(title=title, script=script, project=game["project"], exe=exe,
                     launcher=launcher, process_names=processes,
                     legacy_backup="Sakura.hcb.original" if index == 0 else "script.original",
                     legacy_last_slot=last_slot, previous=list(earlier))
        manifest[script] = delta
    if args.sakura_v020_hcb:
        raw = args.sakura_v020_hcb.read_bytes()
        delta, _ = build_sakura.build(raw)
        if delta["original"] != build_sakura.CHINESE_V020:
            raise ValueError("Expected the Sakura v0.2.0 script.")
        variant = dict(manifest[SAKURA["script"]], **delta)
        variant.update(title="樱花萌放 · 汉化 v0.2.0", inline_layout=inline_layout(Hcb(raw)), previous=[])
        variants[delta["original"]] = variant
    if args.hd_translation_dir:
        direct = json.loads((PACKAGE / "direct-hd.json").read_text("ascii"))
        by_script = {source["script"]: source for source in direct["games"]}
        for game in build_hd.GAMES:
            source = by_script[game["script"]]
            base = (args.workspace / game["folder"] / source["native"]).read_bytes()
            raw = (args.hd_translation_dir / source["directory"] / source["script"]).read_bytes()
            if (build_hd.digest(base) != source["native_sha256"]
                    or build_hd.digest(raw) != source["translation_sha256"]):
                raise ValueError("The base game or HD 2.2 source HCB does not match.")
            padding = verify_translation(Hcb(base), raw)
            if source["translation_sha256"] == game["sha"]:
                continue
            delta, _ = build_hd.build(raw, dict(game, sha=source["translation_sha256"], trailer_padding=padding))
            variant = dict(manifest[game["script"]], **delta)
            variant.update(title=variant["title"] + " · 汉化 2.2", previous=[])
            variants[delta["original"]] = variant
    ordered = []
    for game in GAMES:
        script = game["script"]
        if script in manifest:
            ordered.append(manifest[script])
            ordered.extend(p for p in variants.values() if p["script"] == script)
    output.write_text(json.dumps(ordered, indent=2), encoding="ascii")


if __name__ == "__main__":
    main()
