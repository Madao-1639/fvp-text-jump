"""Check the seven-game manager on independent copies, without launching games."""
import argparse
import base64
import hashlib
from io import BytesIO
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hoshimemo-engine-rewind"))
import engine_lab as engine


def run(python, *args, cwd, **kwargs):
    subprocess.run([python, "-B", *args], check=True, timeout=45, cwd=cwd, **kwargs)


def sha(path):
    return hashlib.sha256(path.read_bytes()).digest()


def verify_install(app, source):
    key, profile = engine.identify(source)
    with tempfile.TemporaryDirectory(prefix="FVP manager ") as tmp:
        game = Path(tmp)
        for name in (profile.executable, *profile.scripts, *profile.components):
            shutil.copyfile(source/name, game/name)
        for name in profile.scripts:
            side = source/(name + ".rfvp-rewind.json")
            if side.is_file() and not side.is_symlink() and side.stat().st_size <= 16384:
                shutil.copyfile(side, game/side.name)
        (game/"save").mkdir()
        (game/"save/s001.bin").write_bytes(b"sentinel ordinary save")
        (game/".rwbench").mkdir()
        (game/".rwbench/history.sqlite3").write_bytes(b"sentinel rewind history")
        initial = {p: sha(p) for p in game.rglob("*") if p.is_file()}
        for _ in range(2):
            run(app/"runtime/python.exe", app/"player.pyc", "install", game, cwd=app)
        installed = game/".fvp-text-jump/app"
        assert sha(game/"RWBench.dll") == sha(app/"payload"/key/"RWBench.dll")
        assert (installed/"service_api.pyc").is_file() and (installed/"rewind_layout.pyc").is_file()
        assert (installed/"rewind_spec.pyc").is_file() and (installed/"rewind-games.json").is_file()
        check = (
            "import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
            "import player; game=Path(sys.argv[2]); key,p=player.engine.identify(game); "
            "assert key==sys.argv[3]; layout=player.check_installation(game,p,player.paths(game)[1]); "
            "assert layout.route=='dynamic' and len(layout.packet())==44; "
            "launcher=player.engine.launch_lab; launcher.STATE=game; launcher.GAME=game; "
            "launcher.LOADER=game/p.loader; "
            "launcher.subprocess.Popen=lambda *args,**kw:kw['env']; "
            "env=launcher.launch('chunks','test-pipe',layout=layout); "
            "assert env['FVP_REWIND_LAYOUT']==layout.packet().hex() and env['FVP_BENCH_PIPE']=='test-pipe'"
        )
        run(installed/"runtime/python.exe", "-c", check, installed, game, key, cwd=game)
        run(app/"runtime/python.exe", app/"player.pyc", "uninstall", game, cwd=app)
        assert all(sha(path) == digest for path, digest in initial.items())
        assert not (game/".fvp-text-jump").exists() and not (game/"RWBench.dll").exists()
        print(key, "install, reinstall, verify, uninstall and preservation OK")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manager", type=Path)
    parser.add_argument("games", type=Path, nargs="*")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions to run tests")
    manager = args.manager.resolve(strict=True)
    header, data = manager.read_bytes().rsplit(b"#FVP_PAYLOAD#", 1)
    payload = base64.b64decode(data)
    assert hashlib.sha256(payload).hexdigest().encode() in header
    with tempfile.TemporaryDirectory() as tmp, ZipFile(BytesIO(payload)) as package:
        app = Path(tmp)
        assert package.testzip() is None and "service_api.pyc" in package.namelist()
        assert not any(n.lower().endswith((".plugin.dll", ".hcb", ".bin", ".sqlite3"))
                       for n in package.namelist())
        for key in engine.PROFILES:
            assert "payload/" + key + "/RWBench.dll" in package.namelist()
        package.extractall(app)
        run(app/"runtime/python.exe", app/"player.pyc", cwd=app, input=b"0\r\n",
            env=dict(os.environ, FVP_PLAYER_ENTRY=str(manager)))
        for source in args.games:
            verify_install(app, source.resolve(strict=True))


if __name__ == "__main__":
    main()
