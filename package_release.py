"""Package the manager and the independent patches."""

import argparse
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parent
VERSION_FILE = ROOT / "VERSION"
MANAGER = (
    "README.md", "CHANGELOG.md", "LICENSE", "VERSION", "auto.py", "build.py", "build_hd.py", "build_sakura.py",
    "ring.py", "hd-signatures.json", "manage.ps1", "profiles.json", "使用说明.txt",
    "管理补丁.cmd", "package_release.py",
)
SLUGS = ("sakura-moyu", "hoshimemo-hd", "hoshimemo-eh-hd", "iroseka-hd",
         "white-eternity-fhd", "white-eternity-finale-fhd", "irohika-hd", "akaseka-hd")


def command(action):
    return (
        '@echo off\r\n'
        'powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass '
        '-File "%~dp0manage.ps1" ' + action + ' -GameDir "%~dp0.."\r\n'
        'set "result=%errorlevel%"\r\n'
        'pause\r\n'
        'exit /b %result%\r\n'
    ).encode("ascii")


def standalone(profile, version):
    instructions = f"""{profile['title']} 文本回跳补丁 {version}

把整个补丁文件夹放到游戏目录下。关闭游戏，双击「安装.cmd」。
照常用 {profile['launcher']} 启动游戏。
在历史记录中点击画面中线右侧的高亮行回跳，左侧保留语音重播。
最多保留 64 个回跳点。读入旧存档后，从新读到的台词开始记录。

卸载时请关闭游戏，双击「卸载.cmd」。请保留安装时生成的原脚本备份。
回跳专用存档编号为 s600.bin 至 s663.bin。
"""
    return {
        "LICENSE": (ROOT / "LICENSE").read_bytes(),
        "VERSION": VERSION_FILE.read_bytes(),
        "manage.ps1": (ROOT / "manage.ps1").read_bytes(),
        "profiles.json": (json.dumps([profile], indent=2, ensure_ascii=True) + "\n").encode("ascii"),
        "安装.cmd": command("Install"),
        "卸载.cmd": command("Uninstall"),
        "使用说明.txt": instructions.encode("utf-8-sig"),
    }


def write_archive(destination, name, version, files):
    with ZipFile(destination / f"{name}-{version}.zip", "w") as archive:
        for filename, data in sorted(files.items()):
            entry = ZipInfo(name + "/" + filename, (2026, 11, 30, 0, 0, 0))
            entry.compress_type = ZIP_DEFLATED
            archive.writestr(entry, data)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    version = VERSION_FILE.read_text(encoding="ascii").strip()
    args.output.mkdir(parents=True, exist_ok=True)
    profiles = json.loads((ROOT / "profiles.json").read_text("utf-8"))
    if len(profiles) != len(SLUGS):
        raise ValueError(f"Expected {len(SLUGS)} profiles.")
    write_archive(args.output, "fvp-text-jump-manager", version,
                  {name: (ROOT / name).read_bytes() for name in MANAGER})
    for slug, profile in zip(SLUGS, profiles):
        write_archive(args.output, "fvp-text-jump-" + slug, version, standalone(profile, version))


if __name__ == "__main__":
    main()
