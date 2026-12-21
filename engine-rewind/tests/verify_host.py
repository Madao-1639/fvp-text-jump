"""Package regressions. The optional --startup path stops at CRT initialization."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"hoshimemo-engine-rewind"))
import engine_lab as engine


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(game, source):
    key, profile = engine.identify(source)
    game.mkdir()
    for name in (profile.executable, *profile.scripts, *profile.components):
        shutil.copyfile(source/name, game/name)
        side = source/(name+".rfvp-rewind.json")
        if name in profile.scripts and side.is_file() and side.stat().st_size <= 16384:
            shutil.copyfile(side, game/side.name)
    engine.require_engine(game/profile.executable, profile)
    (game/"save").mkdir()
    (game/"save/s001.bin").write_bytes(b"ordinary save sentinel")
    (game/".rwbench").mkdir()
    (game/"_StartGameZH.bat").write_bytes(b"rem leave the old entry alone")
    return key, profile


def execute(app, game, action, *args, fail=False):
    cmd = [app/"runtime/python.exe", "-B", app/"host_manager.py", action, game, *args]
    child = subprocess.run(cmd, cwd=app, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=35)
    output = child.stdout.decode("utf-8", "replace")
    assert bool(child.returncode) == fail and "Traceback" not in output, (action, output)
    return output


def probe(app, game, profile, active, *, loader=False):
    # Exercise the actual 32-bit host and the pinned EXE in a temporary copy.
    # No real saves, resources or translation loader. The last test plugin
    # ends this process before WinMain. Never run this on a user's installation.
    script = r"""
from pathlib import Path
import os, sys, subprocess
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0,sys.argv[1])
import host_manager as m
game = Path(sys.argv[2])
assert (game/'.fvp-test-only').read_bytes() == b'TEST'
key, profile = m.engine.identify(game)
m.verify_host(game, key, profile)
enabled, layout = m.plan(game, key, profile, strict=True)
assert enabled[-1]['id'] == 'ZProbe'
launcher = m.engine.launch_lab
original = subprocess.Popen
procs = []
def test_launch(*args, **kwargs):
    def create(command, **details):
        assert Path(command[0]).resolve() == game/profile.loader
        if profile.chs_files:
            assert len(command) == 1
        else:
            assert command[1] == str(game/profile.executable)
        startup = subprocess.STARTUPINFO()
        startup.dwFlags = subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        if sys.argv[3] == 'loader':
            child = original(command, **details, startupinfo=startup)
        else:
            child = original([str(launcher.ENGINE)], cwd=launcher.GAME, env=details['env'], startupinfo=startup)
        procs.append(child)
        return child
    launcher.subprocess.Popen = create
    try:
        return launcher.launch(*args, **kwargs)
    finally:
        launcher.subprocess.Popen = original
try:
    with m.player.lock(game):
        m.host_session.run(game, profile, enabled, layout, start=test_launch, timeout=7)
except ValueError as exc:
    if not str(exc).startswith("E21"):
        raise
finally:
    for child in procs:
        if child.poll() is None:
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.terminate()
                child.wait(timeout=5)
        print("launcher return code", child.returncode)
assert len(procs)==1 and (sys.argv[3]=='loader' or procs[0].returncode==0)
"""
    child = subprocess.run([app/"runtime/python.exe", "-B", "-c", script, app, game,
                            "loader" if loader else "direct"],
                           cwd=app, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    output = child.stdout.decode("utf-8", "replace")
    assert not child.returncode, output
    for line in ["ZProbe startup-end", "ZProbe io-ok", "ZProbe save-path-ok",
                 "ZProbe dpi-aware", "HighDPI ready", "WindowFix ready"]:
        assert output.count("[FVP] "+line) == 1, output
    assert ("[FVP] Text-Jump ready" in output) == active, output
    print(profile.loader if loader else profile.executable, "startup / IO / save path / DPI OK, Text-Jump", active, flush=True)


def startup(package, source, test_plugin, root, *, loader=False, label=None):
    app = package/"app"
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        game = Path(tmp)/(label or ("game" if loader else "游戏 6"))
        key, profile = prepare(game, source)
        (game/".fvp-test-only").write_bytes(b"TEST")
        execute(app, game, "install")
        for module in (package/"plugins/HighDPI", package/"plugins/WindowFix", test_plugin):
            execute(app, game, "add", module)
        host = game/".fvp-host/app"
        probe(host, game, profile, True, loader=loader)
        execute(host, game, "disable", "Text-Jump")
        probe(host, game, profile, False, loader=loader)
        execute(app, game, "uninstall")
        engine.require_engine(game/profile.executable, profile)
        # The translator may finish releasing the image after returning to its parent.
        time.sleep(0.45)


def transitions(package, source, root):
    app = package/"app"
    bundle = package/"plugins"
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        game = Path(tmp)/"游戏 6"
        key, p = prepare(game, source)
        (game/".rwbench/history.sqlite3").write_bytes(b"existing history")
        initial = {path:digest(path) for path in game.rglob("*") if path.is_file()}
        state = game/".fvp-host"
        host = state/"app"
        dll = state/"plugins/Text-Jump.plugin.dll"
        (game/"RWBench.dll").write_bytes(b"someone else's adapter")
        assert "E01" in execute(app, game, "install", fail=True)
        assert (game/"RWBench.dll").read_bytes() == b"someone else's adapter"
        (game/"RWBench.dll").unlink()
        execute(app, game, "install")
        assert "Text-Jump" in execute(host, game, "check")
        installed = {f:digest(game/f) for f in (p.executable, p.loader, "RWBench.dll", "_StartGameZH.bat")}
        original_dll = dll.read_bytes()
        assert original_dll == (bundle/"Text-Jump/Text-Jump.plugin.dll").read_bytes()
        output = Path(tmp)/"rewind.json"
        execute(host, game, "describe", output)
        data = json.loads(output.read_bytes())
        assert data["game"] == key and data["plugin"]["interface"] == "FvpPlugin"
        assert data["schema"] == "rfvp-rewind/3" and data["kind"] == "plain"
        execute(host, game, "describe", output, fail=True)
        for item in ("HighDPI", "WindowFix"):
            execute(host, game, "add", bundle/item/"plugin.json")
        execute(host, game, "disable", "Text-Jump")
        execute(app, game, "install")
        assert "Text-Jump" not in execute(host, game, "check")
        # A disabled module must not inspect HCB; unrelated modules keep working.
        script = game/next(iter(p.scripts))
        missing = Path(tmp)/"script"
        script.rename(missing)
        assert "HighDPI" in execute(host, game, "check")
        execute(host, game, "enable", "Text-Jump", fail=True)
        missing.rename(script)
        update = Path(tmp)/"update"
        shutil.copytree(bundle/"Text-Jump", update)
        declaration = update/"plugin.json"
        meta = json.loads(declaration.read_bytes())
        for changes in ({"abi_version": 2}, {"id": "../bad"}, {"sha256": "0"*64},
                        {"arch": "x64"}, {"games":[]}, {"interface":"HoshiPlugin"}):
            declaration.write_text(json.dumps(meta | changes), encoding="ascii")
            execute(host, game, "add", update, fail=True)
            assert dll.read_bytes() == original_dll
        # Exercise an actual binary change, maintaining disabled status.
        changed = original_dll + b"test-only-overlay"
        (update/dll.name).write_bytes(changed)
        meta.update(version="0.1.1-test", sha256=hashlib.sha256(changed).hexdigest())
        declaration.write_text(json.dumps(meta), encoding="ascii")
        execute(host, game, "add", update)
        assert dll.read_bytes() == changed and "Text-Jump" not in execute(host, game, "check")
        execute(host, game, "enable", "Text-Jump")
        assert "Text-Jump" in execute(host, game, "check")
        dll.write_bytes(b"changed by user")
        assert "E04" in execute(host, game, "check", fail=True)
        assert "E07" in execute(app, game, "uninstall", fail=True)
        assert dll.read_bytes() == b"changed by user"
        dll.write_bytes(changed)
        execute(host, game, "remove", "Text-Jump")
        assert not dll.exists() and "WindowFix" in execute(host, game, "check")
        execute(host, game, "add", bundle/"Text-Jump")
        assert dll.read_bytes() == original_dll
        assert all(digest(game/f) == d for f,d in installed.items())
        extra = state/"personal.txt"
        extra.write_bytes(b"user")
        assert "E07" in execute(app, game, "uninstall", fail=True)
        assert extra.read_bytes() == b"user"
        extra.unlink()
        execute(app, game, "uninstall")
        assert all(digest(f) == d for f,d in initial.items())
        assert not state.exists() and not (game/"RWBench.dll").exists()
        execute(app, game, "host-only")
        assert "Text-Jump" not in execute(host, game, "check")
        execute(app, game, "uninstall")
        assert all(digest(f) == d for f,d in initial.items())
        print(key, "install, independent update, isolation, export, restore OK", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path)
    parser.add_argument("games", nargs="*", type=Path)
    parser.add_argument("--startup", type=Path, metavar="ZIG", help="Also test the actual EXE startup in a disposable copy")
    parser.add_argument("--work", type=Path)
    parser.add_argument("--loader", action="store_true", help="Use the verified Chinese loader with --startup")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Tests require assertions")
    with tempfile.TemporaryDirectory(dir=args.work) as tmp:
        root = Path(tmp).resolve()
        package = root/"host"
        with ZipFile(args.host) as z:
            assert z.testzip() is None
            assert not any(n.lower().endswith((".lib", ".hcb", ".chb", ".bin", ".pdb", ".sqlite3"))
                           or "zprobe" in n.lower() for n in z.namelist())
            z.extractall(package)
        if args.startup:
            sys.path.insert(0, str(ROOT/"plugin-host"))
            import build
            folder = root/"test"
            folder.mkdir()
            dll = folder/"ZProbe.plugin.dll"
            build.compile_dll(args.startup.resolve(strict=True), folder, dll, ROOT/"tests/host_probe.c")
            meta = json.loads((package/"plugins/Text-Jump/plugin.json").read_bytes())
            meta.update(id="ZProbe", sha256=digest(dll))
            (folder/"plugin.json").write_text(json.dumps(meta), encoding="ascii")
        for source in args.games:
            transitions(package, source.resolve(strict=True), root)
            if args.startup:
                startup(package, source.resolve(strict=True), folder, root, loader=args.loader)


if __name__ == "__main__":
    main()
