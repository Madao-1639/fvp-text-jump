"""Build and launch the engine-only rewind experiment for verified game copies."""

import argparse
from dataclasses import dataclass
import hashlib
import os
import struct
from pathlib import Path
import subprocess
import sys
import tempfile
import uuid
from multiprocessing.connection import Listener


LAB = Path(__file__).resolve().parent
REFERENCE = LAB.parent / "hoshimemo-rewind"
sys.path[:0] = [str(LAB), str(REFERENCE)]

import launch_lab
from prepare_game import PINNED_EXE, STDCALL, SWAPS, edition_imports, fix_bridge_forwarders
from rewind_store import RewindStore
from script_layout import read_asset, require_script
from save_history import SaveHistory
import sqlite3


MEMORY_SWAPS = dict(SWAPS, ReadFile="rw_read", GetFileSize="rw_size", SetFilePointer="rw_seek")
MEMORY_STDCALL = dict(STDCALL, rw_read=20, rw_size=8, rw_seek=16)
FIRST_SLOT = 600
SLOT_COUNT = 64
SNAPSHOT_MAX = 16 * 1024 * 1024


@dataclass(frozen=True)
class Profile:
    directory: Path
    executable: str
    executable_hash: str
    scripts: dict[str, str]
    loader: str = "FVPLoaderGui.exe"
    chs_files: dict[str, str] | None = None

    @property
    def components(self):
        if self.chs_files:
            return {
                self.loader: "af7a5a26cda79c88c2517172d38900384be37b5813d2d0e317fe4293c6db8d01",
                "LoaderDll.dll": "82fae0f44f4ca0c9c37907df74cef2415eeb5fae1cf8d4f36f34ffcaf7e3cc0c",
                "LocaleEmulator.dll": "c79c175fdad174aa46a72197d148316299a56f950aaab1b84930d09ee1084a88",
                "FONTCHANGER.dll": "b8d57d848aa152cc6e3ca2c9bb1b527945bccec556e6d48eed598f7e9fa8a308",
                **self.chs_files,
            }
        return {n: launch_lab.PINNED_FILES[n] for n in ("FVPKernel.dll", "FVPLoaderGui.exe")}

    @property
    def game(self):
        return self.directory / "game"

    @property
    def state(self):
        return self.game / ".rwbench"

    @property
    def engine(self):
        return self.game / self.executable


PROFILES = {
    "hoshimemo-hd": Profile(LAB, "Hoshimemo_HD.exe", PINNED_EXE, {
        ".Hoshimemo_HD.hcb": "224ecf63f635d3229de0022ce880932fd034f20cb7985960ee68a9a38d7edc5c",
        "Hoshimemo_HD.hcb": "e23b7958f897392e3535370956b7c9a722c562f0a6d65e91d589cfdd2b741802",
    }),
    "hoshimemo-eh-hd": Profile(LAB / "variants" / "hoshimemo-eh-hd", "HoshimemoEH_HD.exe",
                               "91ad9f6b0a87a48e5db088ea87e4ddb02a72e0be9468266068996a5bfd6b98f0", {
        ".HoshimemoEH_HD.hcb": "a83f9c38cb69613835b21a0e08393db7a3114f60be4961fd09dafb95d90f44aa",
        "HoshimemoEH_HD.hcb": "6d45ef890d99e72ae9af156d34f9e571eb3cf7d1db9ec01ca290c1533d867884",
    }),
    "iroseka-hd": Profile(LAB / "variants" / "iroseka-hd", "iroseka_HD.exe",
                         "cacdbe6ba9bb90b3818e0ac748b391681d5483db406b90ea7319204e0c3ab90a", {
        ".iroseka.hcb": "baf7bee965c1bf88a2a4f1a595fa9b66300049a37a1c17835809d1f853869de5",
        "iroseka.hcb": "8c362ff7178628bef90f0d7bf35a48be5ee22f9f762d4c76e86799f6f063c0ff",
    }),
    "irohika-hd": Profile(LAB / "variants" / "irohika-hd", "irohika_HD.exe",
        "adb556478ad608a3a0321f7d3b6e7e3c8394c648ca4758fea80e2ac0c683a492", {
        ".irohika.hcb": "feb0793d045597c327db61a6bbf15b1315efb68b13f2ddbd405dbac264bff054",
        "irohika.hcb": "d1746695bdb16dc7bac9c6f96f207d2e70435b2475f84b21455d9b297207139c",
    }),
    "akaseka-hd": Profile(LAB / "variants" / "akaseka-hd", "akaseka_HD.exe",
        "1747e616fd567cf08c038342422b1707a799db409d6772413ff38a010d0cf74f", {
        ".akaseka.hcb": "bec63a5f0c67b1cb8cfeec4542f872b59ff64c36c91d0779399eeccc2257e3b0",
        "akaseka.hcb": "415155714c5b7d42cbf1713ed56bdd06d3e7627e97e6136b081001ca5951104d",
    }),
    "astralair-fhd": Profile(LAB / "variants" / "astralair-fhd", "WhiteEternity_FHD.exe",
        "844aa56f149d0459a9862060f9b810b45ab64600c21e6dc09b261f7bfbb3fcc5", {
        "WhiteEternity.hcb": "2dab16d72ad628560c613919901187358a0633d362e123aa31c6fe8e84483a0a",
    }, "WhiteEternityCHS.exe", {
        "hook.ini": "94fe622f22eb47ce49fbb27c5781b484849d31cf20c6c082986df1cfb4ec20b3",
        "snow.ttf": "c15ff5fb1b7b56f0c5072bd8fdf0239a194a18fdd889554631e1c6ad1efb4d49",
    }),
    "astralair-finale-fhd": Profile(LAB / "variants" / "astralair-finale-fhd", "AstralAir_FHD_Finale.exe",
        "f98ca060cbe6d410ac95b81b60406517741f402e2c8ac89803d9293a25bf52c5", {
        "AstralAirFinale.hcb": "f41dc76a0b189eaf546d25c67ad0ab7681e6c0ff97716d718cea08d356445d2c",
    }, "WhiteEternityFD_CHS.exe", {
        "hook.ini": "90189209f48c61e21ea4a270c0bff2c7cf0464c71a8d0daa474bf455b9f6cb35",
        "snow_fd.ttf": "824f75ca4ba6f0ae5fada9f76cba02df85265c963e9ec6ac960c2d2275b2f372",
    }),
}


def digest(path):
    launch_lab.validate_local(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def identify(game):
    hits = [(key, p) for key, p in PROFILES.items() if (game / p.executable).is_file()]
    if not hits:
        names = "、".join(p.executable for p in PROFILES.values())
        raise ValueError(f"未找到受支持的引擎 EXE。请选择含以下文件之一的游戏根目录。\n{names}\n"
                         "白永两作需 FHD 的 CHS 移植汉化，单独的 -CN.exe 或 -CNtest.exe 不适用。")
    if len(hits) > 1:
        raise ValueError("目录中有多款游戏，请分开安装。检测到 " + "、".join(p.executable for _, p in hits))
    return hits[0]


def require_file(path, expected, kind, hint):
    launch_lab.validate_local(path)
    data = read_asset(path, kind, hint)
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected:
        raise ValueError(f"{kind} {path.name} 版本不匹配。{hint}\n"
                         f"实际 SHA-256 {actual}\n需要 SHA-256 {expected}")
    return data


def require_engine(path, profile):
    return require_file(path, profile.executable_hash, "游戏引擎",
                        f"请恢复对应版本的 {profile.executable}。如已装旧版回跳，请先用原管理器卸载。")


def require_components(game, profile, loader=None):
    for name, expected in profile.components.items():
        file = loader if loader and name == profile.loader else name
        require_file(game / file, expected, "汉化组件",
                     f"请检查与 {profile.loader} 配套的汉化文件，避免混用不同版本。")


def require_assets(game, profile, loader=None):
    for name, expected in profile.scripts.items():
        require_script(game / name, name, expected)
    require_components(game, profile, loader)


def baseline(profile):
    game = profile.game
    for path in (profile.directory, game, profile.state, game / "save", game / "FVPLOG.ini"):
        launch_lab.validate_local(path)
    for path in game.rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise ValueError(f"Unexpected linked file or directory: {path}")
        launch_lab.validate_local(path)
    require_assets(game, profile)
    original = profile.state / Path(profile.executable).with_suffix(".original")
    return edition_imports(require_engine(original, profile), MEMORY_SWAPS, MEMORY_STDCALL)


def build(compiler, profile):
    executable, recipe = baseline(profile)
    profile.state.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=profile.game, prefix="build-") as folder:
        source = Path(folder)
        exports = source / "bridge.def"
        exports.write_text(recipe, encoding="ascii")
        dll = source / "RWBench.dll"
        environment = os.environ.copy()
        environment["ZIG_GLOBAL_CACHE_DIR"] = str(compiler.parents[2] / "cache")
        environment["ZIG_LOCAL_CACHE_DIR"] = str(compiler.parents[2] / "local-cache")
        # Leave the game's 800 manual slots and its special save slots available.
        subprocess.run([str(compiler), "cc", "-target", "x86-windows-gnu", "-O2", "-Wall", "-Wextra",
                        "-DFVP_RW_NATIVE_FIRST=820", "-DFVP_RW_MEMORY",
                        f'-DFVP_RW_ENGINE_EXE="{profile.executable}"', "-I", str(LAB),
                        "-shared", "-o", str(dll), str(REFERENCE / "bridge.c"),
                        str(LAB / "engine_rewind.c"), str(LAB / "snapshot_memory.c"), str(exports), "-luser32"],
                       check=True, env=environment, cwd=LAB)
        payload = fix_bridge_forwarders(dll.read_bytes(), recipe)
    # Zig's linked output can carry a private ACL into the game directory.
    # Recreate it here so it inherits permissions from the test copy.
    bridge = profile.game / "RWBench.dll"
    with tempfile.NamedTemporaryFile(dir=profile.game, prefix="RWBench-", delete=False) as output:
        staged = Path(output.name)
        output.write(payload)
    try:
        staged.replace(bridge)
    finally:
        staged.unlink(missing_ok=True)
    profile.engine.write_bytes(executable)
    (profile.state / "bridge.sha256").write_text(digest(bridge), encoding="ascii")


def validate(profile):
    executable, _ = baseline(profile)
    expected = (profile.state / "bridge.sha256").read_text(encoding="ascii")
    if profile.engine.read_bytes() != executable or digest(profile.game / "RWBench.dll") != expected:
        raise ValueError("副本中的引擎 EXE 或 RWBench.dll 已变动，请核对安装文件。")


def serve_memory_request(db, connection, history):
    command, number = connection.recv_bytes(64).decode("ascii").split()
    tag = int(number)
    if command in ("B", "S", "L", "X") and 0 <= tag < 800:
        path = history.path(connection.recv_bytes(1024), tag)
        if command == "B":
            history.before[path] = history.fingerprint(path)
        elif command == "S":
            history.save(path, connection.recv_bytes(32 << 20))
        elif command == "X":
            if not path.exists():
                with db.db:
                    history.drop(str(path.relative_to(history.game)))
        else:
            meta = history.load(path)
            connection.send_bytes(struct.pack("<I", len(meta)))
            connection.send_bytes(meta)
            return
        connection.send_bytes(b"Y")
        return
    if not 0 < tag < 1 << 32:
        raise ValueError("Invalid checkpoint ID")
    if command == "D":
        with db.db:
            for point, layout in db.db.execute(
                "SELECT id,layout FROM points WHERE slot>?", (tag,)
            ).fetchall():
                db.remove(point, layout)
        connection.send_bytes(b"Y")
    elif command == "R":
        data = db.get(tag)
        connection.send_bytes(struct.pack("<I", len(data) if data else 0))
        if data:
            connection.send_bytes(data)
    elif command == "W":
        db.put(tag, connection.recv_bytes(SNAPSHOT_MAX))
        oldest, = db.db.execute("SELECT min(slot) FROM points").fetchone()
        connection.send_bytes(struct.pack("<I", oldest or 0))
    else:
        raise ValueError("Unknown checkpoint command")


def serve_memory():
    db = RewindStore(":memory:", count_limit=None)

    history = SaveHistory(db, launch_lab.GAME)
    pipe = rf"\\.\pipe\fvp-engine-rewind-{uuid.uuid4().hex}"
    try:
        with Listener(pipe, family="AF_PIPE") as listener:
            print(f"Launching the workspace test copy: {launch_lab.ENGINE}", flush=True)
            print("Keep this window open until you exit the game.", flush=True)
            launch_lab.launch("chunks", pipe)
            while True:
                with listener.accept() as connection:
                    try:
                        serve_memory_request(db, connection, history)
                    except (EOFError, OSError, ValueError, sqlite3.Error) as error:
                        print(f"Rewind memory bridge: {error}", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", choices=PROFILES, default="hoshimemo-hd")
    parser.add_argument("--build", type=Path)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--full", action="store_true", help="Write full native snapshots to the test directory")
    parser.add_argument("--smoke", action="store_true", help="Open the Chinese copy without serving compressed slots")
    args = parser.parse_args()
    profile = PROFILES[args.variant]
    if args.build:
        build(args.build.resolve(strict=True), profile)
    validate(profile)
    print("校验通过，脚本、引擎及汉化组件符合当前适配要求。", flush=True)
    if args.check or args.build:
        return

    launch_lab.ENGINE = profile.engine
    launch_lab.LOADER = profile.game / profile.loader
    launch_lab.GAME = profile.game
    launch_lab.STATE = profile.state
    with launch_lab.exclusive_session():
        if args.full or args.smoke:
            launch_lab.launch("full")
            if not args.smoke:
                input("Press Enter after exiting the game.")
        else:
            print("Press F7 in the game to select a rewind checkpoint.", flush=True)
            serve_memory()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(str(error))
