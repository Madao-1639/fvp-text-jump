"""Build one self-extracting player CMD from the release DLLs and embedded runtime.

Run under Python 3.12 so sourceless runtime modules match the bundled interpreter.
"""
import argparse
import base64
import hashlib
import io
from pathlib import Path
import py_compile
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parent


def build(release, output):
    if sys.version_info[:2] != (3, 12):
        raise RuntimeError("Use Python 3.12 to compile player modules")
    archive = io.BytesIO()
    with ZipFile(release) as src, ZipFile(archive,"w",ZIP_DEFLATED) as dst:
        for name in src.namelist():
            if name.startswith("payload/") or name.startswith("hoshimemo-rewind/runtime/"):
                dst.writestr(name.removeprefix("hoshimemo-rewind/"),src.read(name))
        dst.write(ROOT/"LICENSE","LICENSE.txt")
        dst.write(ROOT/"hoshimemo-engine-rewind"/"rewind-games.json","rewind-games.json")
        modules = [ROOT/"player.py"]
        for folder,names in (("hoshimemo-engine-rewind",("engine_lab","save_history","script_layout","rewind_layout","rewind_spec","service_api")),
                             ("hoshimemo-rewind",("rewind_store","prepare_game","launch_lab"))):
            modules.extend(ROOT/folder/(n+".py") for n in names)
        with tempfile.TemporaryDirectory() as work:
            for module in modules:
                target = Path(work)/(module.stem+".pyc")
                py_compile.compile(str(module),str(target),dfile=module.name,doraise=True)
                dst.write(target,target.name)
    payload=archive.getvalue()
    header=r"""@echo off
setlocal DisableDelayedExpansion
set "FVP_PLAYER_ENTRY=%~f0"
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop';$dir=Join-Path ([IO.Path]::GetTempPath()) ([Guid]::NewGuid().ToString('N'));[void][IO.Directory]::CreateDirectory($dir);try{$text=[IO.File]::ReadAllText($env:FVP_PLAYER_ENTRY);$data=[Convert]::FromBase64String($text.Substring($text.LastIndexOf('#FVP_PAYLOAD#')+13));$hash=[BitConverter]::ToString(([Security.Cryptography.SHA256]::Create()).ComputeHash($data)).Replace('-','');if($hash -ne 'DIGEST'){throw 'Damaged manager payload'};$zip=Join-Path $dir 'package.zip';[IO.File]::WriteAllBytes($zip,$data);$app=Join-Path $dir 'app';Add-Type -AssemblyName System.IO.Compression.FileSystem;[IO.Compression.ZipFile]::ExtractToDirectory($zip,$app); & (Join-Path $app 'runtime\python.exe') (Join-Path $app 'player.pyc');$result=$LASTEXITCODE}finally{[IO.Directory]::Delete($dir,$true)};exit $result"
set "result=%errorlevel%"
pause
exit /b %result%
#FVP_PAYLOAD#
"""
    output.write_bytes(header.replace("DIGEST",hashlib.sha256(payload).hexdigest()).replace("\n","\r\n").encode("ascii")+base64.encodebytes(payload))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("release",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    build(args.release,args.output)
