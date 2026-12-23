"""Build only the 32-bit CN HD Port extension. No game files are used."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent
ENGINE = ROOT / "hoshimemo-engine-rewind"
PLUGIN = ROOT / "steam-plugin"
COMPATIBILITY = json.loads((PLUGIN / "rewind.json").read_bytes())
VERSION = COMPATIBILITY["implementation"]["version"]
ABI = COMPATIBILITY["plugin"]["abi_version"]
if (COMPATIBILITY["schema"] != "rfvp-rewind/3" or COMPATIBILITY["kind"] != "plain"
        or COMPATIBILITY["game"] != "hoshimemo-steam" or ABI != 1
        or COMPATIBILITY["plugin"]["interface"] != "HoshiPlugin"
        or COMPATIBILITY["plugin"]["arch"] != "x86"):
    raise ValueError("Incompatible Steam plugin declaration")
DLL = "FVP-Text-Jump.plugin.dll"
RUNTIME = "FVP-Text-Jump"
SERVICE = "FVP-Text-Jump.exe"
SOURCES = [PLUGIN / name for name in ("entry.c", "steam_adapter.c", "service_client.c")]
SOURCES += [ENGINE / name for name in ("engine_rewind.c", "profiles.c", "snapshot_memory.c")]
MINIZ = PLUGIN / "miniz"
MINIZ_SOURCES = [MINIZ / name for name in ("miniz.c", "miniz_tdef.c", "miniz_tinfl.c")]


def compiler(zig):
    return [str(zig), "cc", "-target", "x86-windows-gnu", "-std=c11", "-O2", "-Wall", "-Wextra",
            "-Werror", "-DFVP_RW_NATIVE_FIRST=820", "-DFVP_HOST_PLUGIN",
            '-DPLUGIN_VERSION="' + VERSION + '"', f"-DHOSHI_PLUGIN_ABI={ABI}",
            "-I", str(ENGINE), "-I", str(PLUGIN)]


def x86(path):
    raw = path.read_bytes()
    pe = struct.unpack_from("<I", raw, 60)[0]
    return raw[pe:pe+6] == b"PE\x00\x00\x4c\x01"



def compile_service(zig, output, *, test=False):
    """Build the 32-bit native rewind service with the system SQLite DLL."""
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="FVP service ", dir=str(output.parent)) as tmp:
        work = Path(tmp)
        base = [str(zig), "cc", "-target", "x86-windows-gnu", "-std=c11", "-O2",
                "-DMINIZ_NO_STDIO", "-DMINIZ_NO_TIME", "-DMINIZ_NO_ARCHIVE_APIS",
                "-I", str(PLUGIN), "-I", str(MINIZ)]
        if test:
            base.append("-DFVP_SERVICE_TEST")
        objects = []
        service_obj = work / "service_native.o"
        subprocess.run(base + ["-Wall", "-Wextra", "-Werror", "-c", "-o", str(service_obj),
                               str(PLUGIN / "service_native.c")], check=True)
        objects.append(service_obj)
        for source in MINIZ_SOURCES:
            obj = work / (source.stem + ".o")
            subprocess.run(base + ["-w", "-c", "-o", str(obj), str(source)], check=True)
            objects.append(obj)
        subprocess.run(base + ["-s", "-o", str(output), *map(str, objects),
                               "-lbcrypt", "-lshell32", "-ladvapi32"], check=True)


def manifest(service, path):
    lines = ["static const struct {const wchar_t *name; DWORD size; const char *sha;} runtime_files[] = {"]
    for item in sorted(service.iterdir()):
        if not item.is_file():
            continue
        raw = item.read_bytes()
        lines.append('    {L"%s", %d, "%s"},' % (item.name, len(raw), hashlib.sha256(raw).hexdigest()))
    lines.append("};")
    path.write_text("\n".join(lines) + "\n", encoding="ascii")


def build(zig, runtime, output):
    del runtime  # CLI compatibility with the shared release driver.
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        temp = Path(work)
        package = temp / "package"
        folder = package / "plugin"
        folder.mkdir(parents=True)
        service = folder / RUNTIME
        service.mkdir()
        shutil.copyfile(PLUGIN / "rewind.json", service / "rewind.json")
        compile_service(zig, service / SERVICE)
        if not x86(service / SERVICE):
            raise ValueError("Expected 32-bit service")
        expected = {SERVICE, "rewind.json"}
        actual = {item.name for item in service.iterdir()}
        if actual != expected:
            raise ValueError("Unexpected runtime files: %s" % sorted(actual - expected))
        manifest(service, temp / "runtime_manifest.h")
        subprocess.run(compiler(zig) + ["-I", str(temp), "-shared", "-s", "-o", str(folder/DLL),
                                       *map(str, SOURCES), "-luser32", "-lbcrypt"], check=True, cwd=temp)
        if not x86(folder / DLL):
            raise ValueError("Expected 32-bit DLL")
        shutil.copyfile(PLUGIN / "README.md", package / "Steam-Plugin.md")
        shutil.copyfile(ROOT / "LICENSE", package / "LICENSE.txt")
        if (MINIZ / "MINIZ-LICENSE.txt").is_file():
            shutil.copyfile(MINIZ / "MINIZ-LICENSE.txt", package / "MINIZ-LICENSE.txt")
        archive = temp / "out.zip"
        with ZipFile(archive, "w", ZIP_DEFLATED) as out:
            for path in sorted(package.rglob("*")):
                if path.is_file() and path.suffix.lower() != ".lib":
                    out.write(path, path.relative_to(package).as_posix())
        with ZipFile(archive) as check:
            if check.testzip() or [n for n in check.namelist() if n.endswith(".plugin.dll")] != ["plugin/"+DLL]:
                raise ValueError("Invalid plugin archive")
        archive.replace(output)
    print(hashlib.sha256(output.read_bytes()).hexdigest(), output.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("zig", type=Path)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.zig.resolve(strict=True), args.runtime.resolve(strict=True), args.output.resolve())
