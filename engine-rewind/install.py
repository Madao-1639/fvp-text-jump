"""Create a separate playable copy from a supported local Chinese installation."""
from dataclasses import replace
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "hoshimemo-engine-rewind"))
from script_layout import read_asset, require_script
from engine_lab import baseline, digest, identify, require_engine, validate


def install(source):
    source = source.resolve(strict=True)
    key, profile = identify(source)
    if profile.game.exists():
        raise ValueError(f"此副本已存在，请直接启动 {profile.game}")
    if source in ROOT.parents or source == ROOT or ROOT in source.parents:
        raise ValueError("请将补丁与原游戏放在互相独立的目录。")
    scripts = {}
    for name, expected in profile.scripts.items():
        candidate = source / name
        try:
            require_script(candidate, name, expected)
        except ValueError as primary:
            backup = source / (name + ".fvp-jump.original")
            if not backup.is_file():
                raise
            try:
                require_script(backup, name, expected)
            except ValueError as secondary:
                raise ValueError(f"{primary}\n备用脚本也无法使用。{secondary}") from secondary
            candidate = backup
        scripts[name] = candidate
    require_engine(source / profile.executable, profile)
    profile.directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=profile.directory) as stage:
        test = replace(profile, directory=Path(stage))
        test.state.mkdir(parents=True)
        for name, src in scripts.items():
            shutil.copyfile(src, test.game / name)
        for name in profile.components:
            (test.game / name).write_bytes(read_asset(source / name, "汉化组件",
                                                    f"请补齐与 {profile.loader} 配套的汉化文件。"))
        shutil.copyfile(source / profile.executable, test.state / Path(profile.executable).with_suffix(".original"))
        exe, _ = baseline(test)
        test.engine.write_bytes(exe)
        dll = test.game / "RWBench.dll"
        shutil.copyfile(ROOT / "payload" / key / dll.name, dll)
        (test.state / "bridge.sha256").write_text(digest(dll), encoding="ascii")
        for src in source.iterdir():
            if src.is_file() and src.suffix.lower() in {".bin", ".ani"}:
                shutil.copyfile(src, test.game / src.name)
        for name in ("font", "graph", "movie", "movei", "meffect"):
            if (source / name).is_dir():
                shutil.copytree(source / name, test.game / name)
        (test.game / "save").mkdir()
        import os
        runtime = os.path.relpath(ROOT / "hoshimemo-rewind/runtime/python.exe", profile.game)
        launcher = os.path.relpath(ROOT / "hoshimemo-engine-rewind/engine_lab.py", profile.game)
        (test.game / "_StartGameZH.bat").write_text(
            f'@echo off\n"%~dp0{runtime}" "%~dp0{launcher}" --variant {key} %*\nif errorlevel 1 pause\n',
            encoding="ascii")
        validate(test)
        test.game.rename(profile.game)
    print("安装完成，请双击", profile.game / "_StartGameZH.bat")


if __name__ == "__main__":
    try:
        install(Path(sys.argv[1] if len(sys.argv) == 2 else input("请输入游戏目录：").strip().strip('"')))
    except (OSError, ValueError) as error:
        sys.exit(str(error))
