"""Build the portable ZIP with Zig 0.14.1 and an unpacked Windows embedded Python 3.12."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
ENGINE = ROOT / "hoshimemo-engine-rewind"
SHARED = ROOT / "hoshimemo-rewind"
sys.path.insert(0, str(ENGINE))
from engine_lab import PROFILES, fix_bridge_forwarders


def build(zig, runtime, output):
    with tempfile.TemporaryDirectory(dir=output.parent) as staging:
        temp = Path(staging)
        archive = temp / output.name
        with ZipFile(archive, "w", ZIP_DEFLATED) as package:
            for folder in (ROOT, ENGINE, SHARED, ROOT / "exports"):
                for path in sorted(folder.iterdir()):
                    if path == ROOT / "build_plugin.py":
                        continue  # Separate Steam distribution, with its own adapter and runtime.
                    if path.is_file() and (path.suffix.lower() in {".py", ".md", ".c", ".h", ".def", ".cmd"}
                                           or path.name in ("LICENSE", "rewind-games.json")):
                        package.write(path, path.relative_to(ROOT))
            for path in sorted(runtime.rglob("*")):
                if path.is_file():
                    package.write(path, "hoshimemo-rewind/runtime/" + path.relative_to(runtime).as_posix())
            entry = temp / "chs-entry.exe"
            subprocess.run([str(zig), "cc", "-target", "x86-windows-gnu", "-O2", "-s", "-Wl,--subsystem,windows",
                            str(ROOT / "chs_entry.c"), "-o", str(entry), "-luser32"], check=True)
            package.write(entry, "payload/chs-entry.exe")
            for key, profile in PROFILES.items():
                exports = ROOT / "exports" / (key + ".def")
                dll = temp / (key + ".dll")
                subprocess.run([str(zig), "cc", "-target", "x86-windows-gnu", "-O2", "-s",
                                "-DFVP_RW_NATIVE_FIRST=820", "-DFVP_RW_MEMORY",
                                f'-DFVP_RW_ENGINE_EXE="{profile.executable}"', "-I", str(ENGINE),
                                "-shared", "-o", str(dll), str(SHARED / "bridge.c"),
                                str(ENGINE / "engine_rewind.c"), str(ENGINE / "original_adapter.c"),
                                str(ENGINE / "profiles.c"), str(ENGINE / "snapshot_memory.c"),
                                str(exports), "-luser32"], check=True)
                package.writestr(f"payload/{key}/RWBench.dll",
                                 fix_bridge_forwarders(dll.read_bytes(), exports.read_text("ascii")))
        archive.replace(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("zig", type=Path)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.zig.resolve(strict=True), args.runtime.resolve(strict=True), args.output.resolve())
