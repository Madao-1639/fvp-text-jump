"""Launch the exact test copy and optionally serve its rewind slots."""

import argparse
import hashlib
import msvcrt
import os
import re
import subprocess
import uuid
from contextlib import contextmanager
from multiprocessing.connection import Listener
from pathlib import Path

from prepare_game import GAME, LAB, PINNED_EXE, edition_imports
from rewind_store import RewindStore


STATE = GAME / ".rwbench"
ENGINE = GAME / "Hoshimemo_HD.exe"
LOADER = GAME / "FVPLoaderGui.exe"
DATABASE = LAB / "lab-rewind.db"
PINNED_FILES = {
    "FVPLoaderGui.exe": "73370230f7d23efb5079e5233ae8ee22d1305f7b93fe88cc120fc368fa8278fa",
    "FVPKernel.dll": "ebf2050ed474d03a677d31f5b7f5119092f2db72900b0a9861c234bdadbf7313",
    "RWBench.dll": "fee8e0cb415a57206b4a2ed2cd13fd41170459312b6c0bf3d26f0cbf78c7ece7",
    ".Hoshimemo_HD.hcb": "109aefac33ca7108ab488671a0532b9ee9957bcd5659454cc637d1f686c3abcd",
}


def validate_local(path):
    if path.resolve() != path or (path.is_file() and path.stat().st_nlink != 1):
        raise ValueError(f"检测到链接路径 {path}。请使用独立的本地文件，避免影响其他副本。")


def validate_copy():
    for base in (LAB, GAME, STATE):
        validate_local(base)
    for path in (ENGINE, GAME / "FVPLOG.ini", STATE / "launch.lock", DATABASE,
                 DATABASE.with_suffix(".db-journal"), DATABASE.with_suffix(".db-wal"), DATABASE.with_suffix(".db-shm")):
        validate_local(path)
    for directory in (GAME / "save", STATE):
        validate_local(directory)
        for path in directory.rglob("*"):
            validate_local(path)
    raw = (STATE / "Hoshimemo_HD.original").read_bytes()
    if hashlib.sha256(raw).hexdigest() != PINNED_EXE or ENGINE.read_bytes() != edition_imports(raw)[0]:
        raise ValueError("The laboratory executable did not match")
    for name, digest in PINNED_FILES.items():
        asset = GAME / name
        validate_local(asset)
        if hashlib.sha256(asset.read_bytes()).hexdigest() != digest:
            raise ValueError(f"The test copy no longer has the expected {name}")


@contextmanager
def exclusive_session():
    with (STATE / "launch.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise ValueError("回跳服务正在运行或无法取得独占锁。请先退出游戏并关闭原服务窗口。") from error
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def launcher_cache(executable):
    encoded = str(executable).encode("utf-16-le")
    return b"STmoeSTmoechu>_<" + (len(encoded) // 2).to_bytes(4, "little") + encoded + b"\0\0\0"


def launch(mode, pipe=None, *, layout=None, plugin_session=None):
    (STATE / mode).mkdir(exist_ok=True)
    env = os.environ.copy()
    env["FVP_BENCH_ROOT"] = str(GAME)
    env.pop("FVP_HOST_SESSION", None)
    env.pop("FVP_HOST_PLUGINS", None)
    if plugin_session is not None:
        env["FVP_HOST_SESSION"], env["FVP_HOST_PLUGINS"] = plugin_session
    env.pop("FVP_REWIND_LAYOUT", None)
    if layout is not None:
        env["FVP_REWIND_LAYOUT"] = layout.packet().hex()
        print(f"Rewind LOG {layout.route} | rows {layout.hits} | click {layout.click:#x} | "
              f"globals {layout.selected}/{layout.slots}/{layout.ages}", flush=True)
    env.pop("FVP_BENCH_PIPE", None)
    if pipe:
        env["FVP_BENCH_PIPE"] = pipe
    if LOADER.name.endswith('CHS.exe'):
        return subprocess.Popen([str(LOADER)], cwd=GAME, env=env)
    config = GAME / "FVPLOG.ini"
    # Pin both the argument and the cache to the exact workspace executable.
    config.write_bytes(launcher_cache(ENGINE))
    return subprocess.Popen([str(LOADER), str(ENGINE)], executable=str(LOADER), cwd=GAME, env=env)


def process(db, request):
    request = request.decode("ascii")
    action, slot, file = request.split(" ")
    if not re.fullmatch(r"6[0-9]{2}", slot) or int(slot) > 663:
        raise ValueError("Invalid snapshot slot")
    slot = int(slot)
    if action in {"W", "R"}:
        if not re.fullmatch(r"rwb[0-9a-f]{1,4}\.tmp", file, re.IGNORECASE):
            raise ValueError("Invalid scratch file")
        temp = STATE / file
        if temp.resolve() != temp or not temp.is_file():
            raise ValueError("Scratch file is missing or redirected")
        if action == "W":
            if not 0 < temp.stat().st_size <= 16 * 1024 * 1024:
                raise ValueError("Invalid native snapshot size")
            raw = temp.read_bytes()
            point = db.put(slot, raw)
            if point is None:
                return b"N"
            print(f"Captured rewind point {point}, slot {slot}, {len(raw)} bytes", flush=True)
        else:
            raw = db.get(slot)
            if raw is None:
                return b"N"
            temp.write_bytes(raw)
    elif action == "Q":
        size = db.size(slot)
        return f"Y{size}".encode("ascii") if size is not None else b"N"
    elif action == "D":
        if not db.exists(slot):
            return b"N"
        db.discard(slot)
    else:
        raise ValueError("Invalid bridge command")
    return b"Y"


def serve(args):
    db = RewindStore(":memory:" if args.memory else DATABASE, byte_limit=args.budget_mib << 20)
    pipe = rf"\\.\pipe\fvp-rewind-lab-{uuid.uuid4().hex}"
    try:
        with Listener(pipe, family="AF_PIPE") as listener:
            print(f"Launching the workspace test copy: {ENGINE}", flush=True)
            print("Keep this window open until you exit the game.", flush=True)
            launch("chunks", pipe)
            while True:
                with listener.accept() as client:
                    try:
                        client.send_bytes(process(db, client.recv_bytes(80)))
                    except (EOFError, OSError, ValueError) as error:
                        print(f"Rewind bridge: {error}", flush=True)
                        try:
                            client.send_bytes(b"N")
                        except OSError:
                            pass
    except KeyboardInterrupt:
        pass
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("full", "chunks"))
    parser.add_argument("--budget-mib", default=32, type=int)
    parser.add_argument("--memory", action="store_true", help="Keep rewind snapshots only until the launcher exits")
    parser.add_argument("--check", action="store_true", help="Check the workspace copy without launching the game")
    args = parser.parse_args()
    validate_copy()
    if args.check:
        print(f"Verified test copy: {ENGINE}")
        print(f"Verified save redirect: {STATE / args.mode}")
        print(f"Rewind database: {DATABASE}")
        return
    with exclusive_session():
        if args.mode == "chunks":
            serve(args)
        else:
            launch("full")
            input("Press Enter after exiting the game.")


if __name__ == "__main__":
    main()
