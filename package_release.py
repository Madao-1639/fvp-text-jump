"""Package the manager and the independent patches."""

import argparse
import json
import shutil
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import build_hd
import direct


ROOT = Path(__file__).resolve().parent
VERSION_FILE = ROOT / "VERSION"
MANAGER = (
    "README.md", "CHANGELOG.md", "LICENSE", "VERSION", "auto.py", "build.py", "build_hd.py", "build_sakura.py",
    "ring.py", "hd-signatures.json", "manage.ps1", "profiles.json", "使用说明.txt",
    "管理补丁.cmd", "package_release.py", "docs/hcb-text-jump.md",
    "direct.py", "direct-hd.json",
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
            entry.compress_type = ZIP_DEFLATED
            archive.writestr(entry, data)


def embedded_files(game_root, archive):
    config = json.loads((ROOT / "direct-hd.json").read_text("ascii"))
    specs = {game["script"]: game for game in config["games"]}
    profiles = direct.load_profiles()
    files, index = {}, {}
    with tempfile.TemporaryDirectory(prefix="fvp-hd-bundle-") as folder:
        temp = Path(folder).resolve()
        unpacked = direct.unpack_archive(temp, config, archive)
        for game in build_hd.GAMES:
            spec = specs[game["script"]]
            source = (game_root / game["folder"]).resolve(strict=True)
            native = direct.safe_path(source, spec["native"])
            direct.require(direct.digest(native) == spec["native_sha256"], f"Unexpected base script: {spec['native']}")
            local = direct.safe_path(source, spec["script"])
            current = direct.digest(local)
            matches = [p for p in profiles if p["script"] == spec["script"]
                       and current in (p["original"], p["patched"])]
            direct.require(len(matches) == 1, f"The local translation is not uniquely verified: {local.name}")
            profile, = matches
            merged = temp / local.name
            if current == profile["patched"]:
                shutil.copyfile(local, merged)
            else:
                direct.merge_hcb(local, profile, merged)

            install_files = direct.translation_files(unpacked, spec, profile, merged)
            fingerprints = {}
            for name, preset in install_files.items():
                if preset is None:
                    fingerprints[name] = None
                    continue
                expected = profile["patched"] if name == spec["script"] else direct.digest(preset)
                if name not in (spec["script"], "README.zh-hd-2.2.txt"):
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
            index[spec["script"]] = {"original": profile["original"], "files": fingerprints}
    files[f"{direct.BUNDLE}/index.json"] = (json.dumps({"games": index}, indent=2) + "\n").encode("ascii")
    return files


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--embedded-hd-root", type=Path, help="Build a local manager from the three installed HD games.")
    parser.add_argument("--hd-translation-pack", type=Path, help="The verified 2.2 archive used to check companion files.")
    args = parser.parse_args()
    if bool(args.embedded_hd_root) != bool(args.hd_translation_pack):
        parser.error("--embedded-hd-root and --hd-translation-pack must be used together")
    version = VERSION_FILE.read_text(encoding="ascii").strip()
    args.output.mkdir(parents=True, exist_ok=True)
    manager = {name: (ROOT / name).read_bytes() for name in MANAGER}
    if args.embedded_hd_root:
        manager.update(embedded_files(args.embedded_hd_root, args.hd_translation_pack))
        write_archive(args.output, "fvp-text-jump-manager-local-hd", version, manager)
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
