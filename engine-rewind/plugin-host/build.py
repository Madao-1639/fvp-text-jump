"""Build the standalone seven-game host and three separately usable plugin packs."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ENGINE = ROOT / "hoshimemo-engine-rewind"
SHARED = ROOT / "hoshimemo-rewind"
sys.path.insert(0, str(ENGINE))
import engine_lab as engine
from prepare_game import image_layout

VERSION = "0.1.0-preview.1"
PLUGINS = ("Text-Jump", "HighDPI", "WindowFix")


def compile_dll(zig, folder, target, *args):
    subprocess.run([str(zig), "cc", "-target", "x86-windows-gnu", "-std=c11",
                    "-O2", "-s", "-Wall", "-Wextra", "-Werror", "-shared",
                    "-I", str(HERE), "-I", str(ENGINE), "-I", str(folder),
                    "-o", str(target), *map(str, args), "-luser32"], check=True, cwd=folder)
    image_layout(target.read_bytes())


def native(zig, temp, app, modules):
    recipes = {(ROOT/"exports"/(key+".def")).read_text("ascii") for key in engine.PROFILES}
    if len(recipes) != 1:
        raise ValueError("Verify the shared host ABI before adding a new engine")
    recipe = recipes.pop()
    symbol = "GetStartupInfoA = KERNEL32.GetStartupInfoA"
    if recipe.count(symbol) != 1:
        raise ValueError("Missing FVP startup callback")
    recipe = recipe.replace(symbol, "GetStartupInfoA = fvp_start@4")
    exports = temp/"host.def"
    exports.write_text(recipe, encoding="ascii")
    (temp/"games.h").write_text(
        "static const struct {const char *id, *exe; const wchar_t *filename;} games[] = {\n" +
        "".join(f'    {{"{key}", "{p.executable}", L"{p.executable}"}},\n'
                for key, p in engine.PROFILES.items())+"};\n", encoding="ascii")
    host = temp/"RWBench.dll"
    compile_dll(zig, temp, host, HERE/"host.c", exports, "-lbcrypt", "-lshell32")
    (app/host.name).write_bytes(engine.fix_bridge_forwarders(host.read_bytes(), recipe))
    for name in PLUGINS:
        folder = modules/name
        folder.mkdir(parents=True)
        dll = folder/(name+".plugin.dll")
        if name == "Text-Jump":
            compile_dll(zig, temp, dll, "-DFVP_RW_MEMORY", "-DFVP_RW_NATIVE_FIRST=820",
                        "-DFVP_SEVEN_PLUGIN", SHARED/"bridge.c", ENGINE/"original_adapter.c",
                        ENGINE/"engine_rewind.c", ENGINE/"profiles.c", ENGINE/"snapshot_memory.c")
        else:
            compile_dll(zig, temp, dll, HERE/("high_dpi.c" if name == "HighDPI" else "window_fix.c"))
        manifest = dict(id=name, interface="FvpPlugin", abi_version=1, arch="x86", version=VERSION,
                        games=list(engine.PROFILES), sha256=hashlib.sha256(dll.read_bytes()).hexdigest())
        (folder/"plugin.json").write_text(json.dumps(manifest, indent=2)+"\n", encoding="ascii")


def runtime(src, app):
    target = app/"runtime"
    target.mkdir()
    for name in ("python.exe", "python312.dll", "python312.zip", "vcruntime140.dll", "LICENSE.txt",
                 "vcruntime140_1.dll", "_multiprocessing.pyd", "_overlapped.pyd", "_queue.pyd",
                 "_socket.pyd", "_sqlite3.pyd", "select.pyd", "sqlite3.dll"):
        path = src/name
        if not path.is_file():
            path = src/"DLLs"/name
        if not path.is_file() and name == "vcruntime140_1.dll":
            continue
        if name.endswith((".exe", ".pyd", ".dll")):
            image_layout(path.read_bytes())
        shutil.copyfile(path, target/name)
    (target/"python312._pth").write_bytes(b"python312.zip\r\n.\r\n..\r\n")
    for folder, names in (
        (ROOT, ["player.py", "LICENSE"]),
        (HERE, ["host_manager.py", "host_session.py"]),
        (ENGINE, ["engine_lab.py", "save_history.py", "script_layout.py", "rewind_layout.py",
                  "rewind_spec.py", "rewind-games.json", "service_api.py"]),
        (SHARED, ["rewind_store.py", "prepare_game.py", "launch_lab.py"]),
    ):
        for name in names:
            shutil.copyfile(folder/name, app/name)


def archive(folder, target, paths):
    with ZipFile(target, "w", ZIP_DEFLATED) as out:
        for file in sorted(paths):
            if file.is_file() and file.suffix.lower() != ".lib":
                out.write(file, file.relative_to(folder))


def build(zig, src, output):
    output.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        temp = Path(tmp)
        folder = temp/"package"
        app = folder/"app"
        app.mkdir(parents=True)
        native(zig, temp, app, folder/"plugins")
        runtime(src, app)
        guide = (HERE/"README.md").read_text("utf-8").replace("](SDK.md)", "](sdk/SDK.md)")
        (folder/"README.md").write_bytes(guide.encode("utf-8"))
        cmd = (HERE/"FVP-Plugin-Host.cmd").read_text("ascii")
        (folder/"FVP-Plugin-Host.cmd").write_bytes(cmd.replace("\n", "\r\n").encode("ascii"))
        sdk = folder/"sdk"
        sdk.mkdir()
        for name in ("fvp_plugin.h", "high_dpi.c", "window_fix.c", "SDK.md"):
            shutil.copyfile(HERE/name, sdk/name)
        shutil.copyfile(ROOT/"LICENSE", folder/"LICENSE")
        archive(folder, temp/"host.zip", folder.rglob("*"))
        for name in PLUGINS:
            archive(folder, temp/(name+".zip"), [folder/"LICENSE", *(folder/"plugins"/name).iterdir()])
        for name in ("host", *PLUGINS):
            label = "FVP-Plugin-Host" if name == "host" else "FVP-"+name
            (temp/(name+".zip")).replace(output/f"{label}-{VERSION}-x86.zip")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zig", type=Path)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.zig.resolve(strict=True), args.runtime.resolve(strict=True), args.output.resolve())
