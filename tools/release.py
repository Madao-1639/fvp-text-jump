"""Package and test the original engine release, without any game files."""
import argparse
import base64
import hashlib
from io import BytesIO
from pathlib import Path
import re
import subprocess
import sys
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "engine-rewind"


def run(script, *args):
    subprocess.run([sys.executable, "-B", ENGINE / script, *args], cwd=ROOT, check=True)


def validate(package):
    with ZipFile(package) as z:
        if z.testzip():
            raise ValueError("Damaged ZIP")
        for entry in z.namelist():
            if (entry.startswith("/") or "\\" in entry or ":" in entry or ".." in entry.split("/")
                    or entry.lower().endswith((".hcb", ".chb", ".bin", ".lib", ".sqlite3", ".sav",
                                               ".log", ".pdb", ".ttf", ".bak", ".original"))):
                raise ValueError(f"Unexpected release file {entry}")


def main(zig, runtime, out):
    version = (ROOT / "VERSION").read_text("ascii").strip()
    if not re.fullmatch(r"[0-9]+\.[0-9]+", version) or sys.version_info[:2] != (3, 12):
        raise ValueError("Check VERSION and use Python 3.12")
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise ValueError("Use a new empty output directory")
    portable = out / f"fvp-engine-rewind-{version}.zip"
    cmd = out / "FVP-Text-Jump.cmd"
    steam = out / "FVP-Text-Jump-Hoshi-Steam-0.1.0-beta.3.zip"
    run("hoshimemo-engine-rewind/test_script_layout.py", "-v")
    run("hoshimemo-engine-rewind/test_save_history.py")
    run("tests/test_host_session.py", "-v")
    run("build_release.py", zig, runtime, portable)
    run("build_player.py", portable, cmd)
    run("tests/verify_manager.py", cmd)
    validate(BytesIO(base64.b64decode(cmd.read_bytes().rsplit(b"#FVP_PAYLOAD#", 1)[1])))
    run("plugin-host/build.py", zig, runtime, out)
    run("tests/verify_host.py", next(out.glob("FVP-Plugin-Host-*.zip")))
    run("build_plugin.py", zig, runtime, steam)
    run("tests/verify_steam.py", zig, steam)
    files = sorted(out.glob("*.zip"))
    if len(files) != 6 or len(list(out.iterdir())) != 7:
        raise ValueError("Expected six ZIPs and one CMD")
    for item in files:
        validate(item)
    rows = [hashlib.sha256(item.read_bytes()).hexdigest()+"  "+item.name for item in [cmd, *files]]
    (out/f"SHA256-{version}.txt").write_bytes(("\n".join(rows)+"\n").encode("ascii"))
    print("\n".join(rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("zig", "runtime", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    main(args.zig.resolve(strict=True), args.runtime.resolve(strict=True), args.output.resolve())
