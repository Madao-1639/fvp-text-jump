"""Package the manager and the independent patches."""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

import build_hd
import direct
import astral


ROOT = Path(__file__).resolve().parent
VERSION_FILE = ROOT / "VERSION"
MANAGER = (
    "README.md", "CHANGELOG.md", "LICENSE", "VERSION", "auto.py", "build.py", "build_hd.py", "build_sakura.py",
    "ring.py", "trigger.py", "hd-signatures.json", "manage.ps1", "profiles.json", "使用说明.txt",
    "管理补丁.cmd", "package_release.py", "docs/hcb-text-jump.md",
    "direct.py", "direct-hd.json", "astral.py",
)
SLUGS = ("sakura-moyu", "hoshimemo-hd", "hoshimemo-eh-hd", "iroseka-hd",
         "white-eternity-fhd", "white-eternity-finale-fhd", "irohika-hd", "akaseka-hd")


def command(action):
    pause = 'if errorlevel 1 pause\r\n' if action == 'Launch' else 'pause\r\n'
    return (
        '@echo off\r\n'
        'powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass '
        '-File "%~dp0manage.ps1" ' + action + ' -GameDir "%~dp0.."\r\n'
        'set "result=%errorlevel%"\r\n'
        + pause + 'exit /b %result%\r\n'
    ).encode("ascii")


def standalone(profiles, version):
    profile = profiles[0]
    instructions = f"""{profile['title']} 文本回跳补丁 {version}

把整个补丁文件夹放到游戏目录下。关闭游戏，双击「安装.cmd」。
双击「启动补丁.cmd」，确认 HCB 已打补丁后进入游戏。也可照常用 {profile['launcher']}。
在历史记录中点击画面中线右侧的高亮行回跳，左侧保留语音重播。
最多保留 64 个回跳点。读入旧存档后，从新读到的台词开始记录。

卸载时请关闭游戏，双击「卸载.cmd」。请保留安装时生成的原脚本备份。
回跳专用存档编号为 s600.bin 至 s663.bin。
"""
    return {
        "LICENSE": (ROOT / "LICENSE").read_bytes(),
        "VERSION": VERSION_FILE.read_bytes(),
        "manage.ps1": (ROOT / "manage.ps1").read_bytes(),
        "profiles.json": (json.dumps(profiles, indent=2, ensure_ascii=True) + "\n").encode("ascii"),
        "安装.cmd": command("Install"),
        "启动补丁.cmd": command("Launch"),
        "卸载.cmd": command("Uninstall"),
        "使用说明.txt": instructions.encode("utf-8-sig"),
    }


def write_archive(destination, name, version, files):
    with ZipFile(destination / f"{name}-{version}.zip", "w") as archive:
        for filename, data in sorted(files.items()):
            entry = ZipInfo(name + "/" + filename, (2026, 11, 30, 0, 0, 0))
            entry.compress_type = ZIP_STORED if len(data) > 30_000_000 else ZIP_DEFLATED
            archive.writestr(entry, data)


def add_embedded_hd(game_root, archive, files, index):
    config = json.loads((ROOT / "direct-hd.json").read_text("ascii"))
    local_folders = {game["script"]: game["folder"] for game in build_hd.GAMES}
    profiles = direct.load_profiles()
    with tempfile.TemporaryDirectory(prefix="fvp-hd-bundle-") as folder:
        temp = Path(folder).resolve()
        unpacked = direct.unpack_archive(temp, config, archive)
        for spec in config["games"]:
            if spec.get("embedded_only"):
                continue
            script = spec["script"]
            source = None
            if script in local_folders:
                source = (game_root / local_folders[script]).resolve(strict=True)
                native = direct.safe_path(source, spec["native"])
                direct.require(direct.digest(native) == spec["native_sha256"], f"Unexpected base script: {spec['native']}")
                local = direct.safe_path(source, script)
            else:
                local = unpacked / spec["directory"] / script
                direct.require(direct.digest(local) == spec["translation_sha256"], f"Unexpected 2.2 script: {script}")
            current = direct.digest(local)
            matches = [p for p in profiles if p["script"] == script
                       and current in (p["original"], p["patched"])]
            direct.require(len(matches) == 1, f"The local translation is not uniquely verified: {local.name}")
            profile, = matches
            merged = temp / local.name
            if current == profile["patched"]:
                shutil.copyfile(local, merged)
            else:
                direct.merge_hcb(local, profile, merged)

            if not spec.get("native_sha256"):
                reference = local.read_bytes()
                direct.require(build_hd.digest(reference) == profile["original"], f"Unexpected reference script: {script}")
                files[f"{direct.BUNDLE}/files/{profile['original']}/{script}"] = reference
            install_files = direct.translation_files(unpacked, spec, profile, merged)
            fingerprints = {}
            for name, preset in install_files.items():
                if preset is None:
                    fingerprints[name] = None
                    continue
                expected = profile["patched"] if name == script else direct.digest(preset)
                if source is not None and name not in (script, "README.zh-hd-2.2.txt"):
                    local_asset = direct.safe_path(source, name)
                    if local_asset.exists():
                        preset = local_asset
                    else:
                        direct.require(name.startswith(("font/", "graph/")), f"Missing local launch file: {name}")
                contents = preset.read_bytes()
                direct.require(build_hd.digest(contents) == expected, f"Unexpected local file: {name}")
                fingerprints[name] = expected
                key = f"{direct.BUNDLE}/files/{expected}/{Path(name).name}"
                files.setdefault(key, contents)
            index[script] = {"original": profile["original"], "files": fingerprints}


def astral_profile(raw, script, launcher, title, source_hash=None, **settings):
    spec = next(game for game in json.loads((ROOT / "direct-hd.json").read_text("ascii"))["games"]
                if game["script"] == script)
    finale = script == astral.FINALE_SCRIPT
    project = astral.PROJECT + " Finale" if finale else astral.PROJECT
    game = dict(build_hd.FHD_GAMES[int(finale)], script=script,
                sha=source_hash or spec["translation_sha256"], project=project)
    profile, patched = build_hd.build(raw, game)
    profile.update(title=title, launcher=launcher, legacy_backup="script.original",
                   legacy_last_slot=599, previous=[], **settings)
    return profile, patched


def add_astral_files(files, index, profile, assets):
    fingerprints = {}
    for name, data in assets:
        fingerprint = build_hd.digest(data)
        files[f"{direct.BUNDLE}/files/{fingerprint}/{Path(name).name}"] = data
        fingerprints[name] = fingerprint
    index[profile["script"]] = {"original": profile["original"], "files": fingerprints}


def add_embedded_astral(archive, files, index):
    with tempfile.TemporaryDirectory(prefix="fvp-astral-bundle-") as folder:
        temp = Path(folder)
        snapshot = temp / "translation.rar"
        direct.require(archive.is_file() and archive.stat().st_size == astral.ARCHIVE_SIZE,
                       "Select the verified AstralAir FHD translation RAR.")
        shutil.copyfile(archive, snapshot)
        direct.require(direct.digest(snapshot) == astral.ARCHIVE_SHA, "The AstralAir FHD archive SHA-256 does not match.")
        assets = [astral.SCRIPT, astral.LAUNCHER, *(f"graph/startmoji_t{i}" for i in range(1, 6))]
        tar = Path(os.environ["SystemRoot"]) / "System32/tar.exe"
        subprocess.run([str(tar), "-xf", str(snapshot), "-C", str(temp), *assets], check=True)
        direct.require(direct.digest(temp / astral.LAUNCHER) == astral.LAUNCHER_SHA, "Unexpected Chinese launcher.")
        profile, patched = astral_profile((temp / astral.SCRIPT).read_bytes(), astral.SCRIPT, astral.LAUNCHER,
                                          "星辰恋曲的白色永恒 FHD · 移植汉化", local_sprites=True,
                                          launch_hashes={astral.LAUNCHER: astral.LAUNCHER_SHA},
                                          process_names=[astral.ENGINE, Path(astral.LAUNCHER).stem, astral.ENGINE + "-CNtest"])
        add_astral_files(files, index, profile, ((name, patched if name == astral.SCRIPT else (temp / name).read_bytes())
                                                for name in assets))
    return profile


def add_embedded_astral_ui(archive, files, index):
    direct.require(archive.is_file() and archive.stat().st_size == astral.UI_ARCHIVE_SIZE,
                   "Select the verified AstralAir FHD UI and video translation ZIP.")
    direct.require(direct.digest(archive) == astral.UI_ARCHIVE_SHA, "The AstralAir FHD UI archive SHA-256 does not match.")
    with ZipFile(archive) as source:
        prefix = "补丁/"
        names = {name.removeprefix(prefix): name for name in source.namelist() if name.startswith(prefix)
                 and not name.endswith("/") and astral.valid_ui_asset(name.removeprefix(prefix))}
        direct.require(all(name in names for name in (*astral.UI_LAUNCH_FILES, astral.UI_SCRIPT)) and
                       all(any(name.startswith(folder) for name in names) for folder in ("graph/", "movei/")),
                       "The AstralAir FHD UI package is incomplete.")
        launch_hashes = {name: build_hd.digest(source.read(names[name])) for name in astral.UI_LAUNCH_FILES}
        profile, patched = astral_profile(source.read(names[astral.UI_SCRIPT]), astral.UI_SCRIPT, astral.UI_LAUNCHER,
                                          "星辰恋曲的白色永恒 FHD · UI 与视频补全", ui_port=True,
                                          launch_hashes=launch_hashes,
                                          process_names=[astral.ENGINE, Path(astral.UI_LAUNCHER).stem, Path(astral.UI_ENGINE).stem])
        add_astral_files(files, index, profile, ((name, patched if name == astral.UI_SCRIPT else source.read(entry))
                                                for name, entry in names.items()))
    return profile


def add_embedded_huohua(archive, script, seven_zip, files, index):
    size, checksum = astral.HUOHUA_ARCHIVES[script]
    direct.require(archive.is_file() and archive.stat().st_size == size, "Select the verified Huohua archive for this game.")
    with tempfile.TemporaryDirectory(prefix="fvp-huohua-") as folder:
        temp = Path(folder).resolve()
        snapshot = temp / ("translation" + archive.suffix)
        shutil.copyfile(archive, snapshot)
        direct.require(direct.digest(snapshot) == checksum, "The Huohua archive SHA-256 does not match.")
        unpacked = temp / "unpacked"
        subprocess.run([str(seven_zip), "x", "-y", "-p1224", "-bso0", f"-o{unpacked}", str(snapshot)], check=True)
        source, = [path.parent for path in unpacked.glob(f"*/{script}")]
        finale = script == astral.FINALE_SCRIPT
        engine = astral.FINALE_ENGINE if finale else astral.ENGINE
        target = engine + "-CN.exe"
        launch = (astral.LOADER, target, astral.LOADER_DLL)
        launch_hashes = {name: direct.digest(source / name) for name in launch}
        title = "星辰恋曲的白色永恒" + (" Finale" if finale else "") + " FHD · 离民补全汉化"
        profile, patched = astral_profile((source / script).read_bytes(), script, astral.LOADER, title,
                                          source_hash=None if finale else astral.HUOHUA_MAIN_SHA,
                                          local_sprites=True, loader_target=target, launch_hashes=launch_hashes,
                                          process_names=[engine, Path(target).stem, engine + "-CNtest", Path(astral.LOADER).stem])
        assets = {name: source / name for name in (script, *launch)}
        for group in ("graph", "movei"):
            resources = list((source / group).iterdir())
            direct.require(resources and all(p.is_file() and astral.valid_sprite_name(p.name) for p in resources),
                           f"Invalid Huohua assets in {group}.")
            assets.update({f"{group}/{p.name}": p for p in resources})
        add_astral_files(files, index, profile, ((name, patched if name == script else path.read_bytes())
                                                for name, path in assets.items()))
    return profile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--embedded-hd-root", type=Path, help="Build a local manager using the previously verified installed HD games.")
    parser.add_argument("--hd-translation-pack", type=Path, help="The verified 2.2 archive used to check companion files.")
    astral_source = parser.add_mutually_exclusive_group()
    astral_source.add_argument("--astral-translation-pack", type=Path, help="Build with the verified AstralAir FHD Chinese port RAR.")
    astral_source.add_argument("--astral-ui-pack", type=Path, help="Build with the verified AstralAir FHD UI and video translation ZIP.")
    astral_source.add_argument("--astral-huohua-main", type=Path, help="Build with the verified Huohua AstralAir FHD ZIP.")
    parser.add_argument("--astral-huohua-finale", type=Path, help="Build with the verified Huohua AstralAir Finale FHD 7z.")
    parser.add_argument("--seven-zip", type=Path, help="Path to 7-Zip or 7-Zip Standalone for building Huohua bundles.")
    args = parser.parse_args()
    if bool(args.embedded_hd_root) != bool(args.hd_translation_pack):
        parser.error("--embedded-hd-root and --hd-translation-pack must be used together")
    huohua = [(archive, script) for archive, script in ((args.astral_huohua_main, astral.SCRIPT),
              (args.astral_huohua_finale, astral.FINALE_SCRIPT)) if archive is not None]
    seven_zip = args.seven_zip
    if huohua and not seven_zip:
        seven_zip = shutil.which("7z") or shutil.which("7za")
        if not seven_zip:
            parser.error("Provide --seven-zip or install 7-Zip on the build machine.")
    version = VERSION_FILE.read_text(encoding="ascii").strip()
    args.output.mkdir(parents=True, exist_ok=True)
    manager = {name: (ROOT / name).read_bytes() for name in MANAGER}
    if args.embedded_hd_root or args.astral_translation_pack or args.astral_ui_pack or huohua:
        index = {}
        profiles = json.loads(manager["profiles.json"])
        if args.embedded_hd_root:
            add_embedded_hd(args.embedded_hd_root, args.hd_translation_pack, manager, index)
        if args.astral_translation_pack or args.astral_ui_pack:
            if args.astral_ui_pack:
                profile = add_embedded_astral_ui(args.astral_ui_pack, manager, index)
            else:
                profile = add_embedded_astral(args.astral_translation_pack, manager, index)
            profiles.append(profile)
        for archive, script in huohua:
            profiles.append(add_embedded_huohua(archive, script, seven_zip, manager, index))
        manager["profiles.json"] = (json.dumps(profiles, indent=2) + "\n").encode("ascii")
        manager[f"{direct.BUNDLE}/index.json"] = (json.dumps({"games": index}, indent=2) + "\n").encode("ascii")
        suffix = f"{len(index)}games" if args.embedded_hd_root else "astralair"
        if args.astral_ui_pack:
            suffix += "-ui"
        if huohua:
            suffix += "-huohua"
        write_archive(args.output, f"fvp-text-jump-manager-local-hd-{suffix}", version, manager)
        return
    profiles = json.loads((ROOT / "profiles.json").read_text("utf-8"))
    by_script = {}
    for profile in profiles:
        by_script.setdefault(profile["script"], []).append(profile)
    if len(by_script) != len(SLUGS):
        raise ValueError(f"Expected {len(SLUGS)} distinct game scripts.")
    write_archive(args.output, "fvp-text-jump-manager", version, manager)
    for slug, variants in zip(SLUGS, by_script.values()):
        write_archive(args.output, "fvp-text-jump-" + slug, version, standalone(variants, version))


if __name__ == "__main__":
    main()
