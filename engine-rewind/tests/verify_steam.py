"""Windows integration checks. Never launch a game or use the user's save folder."""
import argparse
import hashlib
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from zipfile import ZipFile

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent))
sys.path.insert(0, str(TESTS.parent/"hoshimemo-rewind"))
import build_plugin as build
from prepare_game import image_layout


def static_layout(exe, script):
    raw = exe.read_bytes()
    header, u32, off = image_layout(raw)
    assert u32(header+28) == 0x400000
    for site, target in ((0x3f795, 0x38d20), (0x3f7d2, 0x3de90), (0x3eed7, 0x344c0),
                         (0x3f821, 0x33fb0), (0x3d350, 0x384d0), (0x3d7b4, 0x384d0)):
        assert raw[off(site)] == 0xe8
        assert (site + 5 + u32(off(site+1))) & 0xffffffff == target
    for offset, value in ((0x3fca3, 0x43a5e0), (0x3fd7f, 0x437750), (0x403f6, 0x43b9c0)):
        assert u32(off(offset)) == value
    # Only inspect the syscall table, never print or parse scenario text.
    data = script.read_bytes()
    table, = struct.unpack_from("<I", data)
    pos = table + 11 + data[table+10]
    count, = struct.unpack_from("<H", data, pos)
    assert count == 148
    pos += 2
    api = []
    for _ in range(count):
        argc, n = data[pos:pos+2]
        api.append((argc, data[pos+2:pos+2+n].rstrip(b"\0")))
        pos += 2 + n
    assert (api[31], api[76], api[26]) == ((0, b"InputGetDown"), (2, b"PrimHit"), (2, b"HistorySet"))
    print("Steam PE and Chinese VM registration layout OK")


def check_abi(folder, exe, script, legacy):
    before = {p: hashlib.sha256(p.read_bytes()).digest() for p in (exe, script, legacy) if p}
    static_layout(exe, script)
    target = folder / "scn.hcb"
    image = folder / "HoshiMemo_HD.exe"
    runtime = folder / "plugin" / build.RUNTIME

    def probe(code):
        subprocess.run([runtime/"python.exe", "-I", "-B", TESTS/"check_plugin_abi.py",
                        folder, str(code)], check=True, timeout=15, cwd=folder)

    shutil.copyfile(exe, image)
    shutil.copyfile(script, target)
    probe(0)
    probe(3)
    probe(5)
    if legacy:
        shutil.copyfile(legacy, target)
        probe(6)
    target.write_bytes(bytes(script.stat().st_size))
    probe(7)
    shutil.copyfile(script, target)
    image.write_bytes(bytes(exe.stat().st_size))
    probe(4)
    shutil.copyfile(exe, image)
    for name in ("service.py", "rewind.json", "rewind-games.json"):
        item = runtime/name
        original = item.read_bytes()
        item.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        probe(8)
        item.write_bytes(original)
    assert not (folder/"profile").exists()
    assert all(hashlib.sha256(p.read_bytes()).digest() == digest for p, digest in before.items())


def check_session(zig, folder):
    runtime = folder / "plugin" / build.RUNTIME
    # Redirect both known folders inside this throwaway runtime only. Neither
    # the package nor users' actual profiles are touched by the simulation.
    service = runtime/"service.py"
    script = service.read_text(encoding="utf-8")
    start = script.index("def directories():")
    end = script.index("class SteamHistory", start)
    mock = ('def directories():\n    root = Path(__file__).resolve().parents[2]\n'
            '    assert (root / "test-only.flag").is_file()\n'
            '    return root / "profile", root / "state"\n\n\n')
    if not (folder/"scn.hcb").exists():
        mock += ('def read_layout():\n    import struct\n'
                 '    return struct.pack("<11I",1,3067,400,445,490,535,580,800,964,987,984)\n\n')
    service.write_text(script[:start]+mock+script[end:], encoding="utf-8")
    (folder/"test-only.flag").touch()
    saves = folder/"profile/save"
    saves.mkdir(parents=True)
    runner = folder/"session.exe"
    subprocess.run(build.compiler(zig) + ["-s", "-o", runner, TESTS/"steam_session.c",
                   build.ENGINE/"engine_rewind.c", build.ENGINE/"profiles.c",
                   "-luser32", "-lbcrypt"], check=True, cwd=folder)
    save = saves / "s001.bin"
    for mode in ("E10", "E11", "E12", "E0"):
        subprocess.run([runner, mode], cwd=folder, timeout=15, check=True)
    for mode in ("save", "restore", "unavailable", "changed"):
        if mode == "changed":
            save.write_bytes(b"different")
        subprocess.run([runner, mode], cwd=folder, timeout=35, check=True)
        assert (folder/"state/history.sqlite3").is_file()
        assert list(saves.iterdir()) == [save]
        assert save.read_bytes() == (b"different" if mode == "changed" else b"test")
    # A live, responsive service with a malformed layout must leave every
    # callback and call site intact and shut down without waiting for game exit.
    invalid = service.read_text(encoding="utf-8").replace("layout = read_layout()", "layout = bytes(44)")
    service.write_text(invalid, encoding="utf-8")
    subprocess.run([runner, "E15"], cwd=folder, timeout=15, check=True)
    (runtime/"python.exe").rename(runtime/"offline.exe")
    subprocess.run([runner, "E13"], cwd=folder, timeout=15, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zig", type=Path)
    parser.add_argument("package", type=Path)
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--script", type=Path)
    parser.add_argument("--legacy", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions to run tests")
    if bool(args.exe) != bool(args.script) or (args.legacy and not args.exe):
        parser.error("Use --exe and --script together, optionally with --legacy")
    with tempfile.TemporaryDirectory(prefix="FVP Plugin ") as tmp, ZipFile(args.package) as package:
        assert package.testzip() is None
        assert not any(s.lower().endswith((".bin", ".hcb", ".sqlite3")) for s in package.namelist())
        if args.exe:
            fixture = Path(tmp)/"ABI 测试"
            package.extractall(fixture)
            check_abi(fixture, args.exe, args.script, args.legacy)
        folder = Path(tmp)/"session"
        package.extractall(folder)
        if args.script:
            shutil.copyfile(args.script, folder/"scn.hcb")
        if not args.exe:
            subprocess.run([folder/"plugin"/build.RUNTIME/"python.exe", "-I", "-B",
                            TESTS/"check_plugin_abi.py", folder, "4"], cwd=folder,
                           check=True, timeout=15)
        check_session(args.zig.resolve(strict=True), folder)


if __name__ == "__main__":
    main()
