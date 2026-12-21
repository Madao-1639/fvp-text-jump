"""Player-facing in-place installation manager."""
import contextlib
import hashlib
import json
import msvcrt
import os
import shutil
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parent
sys.path.insert(0, str(APP))
import engine_lab as engine

STATE = ".fvp-text-jump"
BAT = "_StartGameZH.bat"
DLL = "RWBench.dll"
ENTRY = b'@echo off\r\n"%~dp0.fvp-text-jump\\app\\runtime\\python.exe" "%~dp0.fvp-text-jump\\app\\player.pyc" launch "%~dp0."\r\nif errorlevel 1 pause\r\n'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        dest = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            dest.unlink()
            raise
    try:
        dest.replace(path)
    finally:
        dest.unlink(missing_ok=True)


def paths(game):
    return game / STATE, game / STATE / "record.json"


@contextlib.contextmanager
def lock(game):
    state = game / ".rwbench"
    engine.launch_lab.validate_local(state)
    state.mkdir(exist_ok=True)
    engine.launch_lab.STATE = state
    with engine.launch_lab.exclusive_session():
        yield


def original_chs(p):
    return "FVP-Original-" + p.loader


def managed(game, p):
    return (p.executable, DLL, BAT) + ((p.loader, original_chs(p)) if p.chs_files else ())


def load_record(record, game, p):
    if not record.is_file():
        raise ValueError("缺少安装记录 record.json。请检查补丁目录与备份，勿直接覆盖安装。")
    try:
        data = json.loads(record.read_text(encoding="utf-8"))
        for name in managed(game, p):
            if not isinstance(data["patched"][name], str):
                raise ValueError
            if data["original"][name] is not None and not isinstance(data["original"][name], str):
                raise ValueError
        return data
    except (ValueError, TypeError, KeyError) as exc:
        raise ValueError("安装记录 record.json 已损坏，请保留补丁目录和备份，勿直接覆盖安装。") from exc


def check_installation(game, p, record):
    hashes = load_record(record, game, p)["patched"]
    for name in managed(game, p):
        engine.require_file(game / name, hashes[name], "已安装文件",
                            "请保留 .fvp-text-jump 备份，检查安装后是否替换过文件。")
    return engine.require_assets(game, p, original_chs(p) if p.chs_files else None)


def install(game):
    key, p = engine.identify(game)
    state, record = paths(game)
    with lock(game):
        if record.exists():
            check_installation(game, p, record)
            print("已安装。请从汉化启动脚本进入游戏。切换补丁版本请先卸载再安装。")
            return
        if state.exists():
            raise ValueError("补丁目录已存在，请检查：" + str(state))
        original_exe = engine.require_engine(game / p.executable, p)
        engine.require_assets(game, p)
        exe, _ = engine.edition_imports(original_exe, engine.MEMORY_SWAPS, engine.MEMORY_STDCALL)
        patch = {p.executable:exe, DLL:(APP/"payload"/key/DLL).read_bytes(), BAT:ENTRY}
        if p.chs_files:
            if (game/original_chs(p)).exists():
                raise ValueError("已有同名启动器，请检查：" + original_chs(p))
            patch[original_chs(p)] = (game/p.loader).read_bytes()
            patch[p.loader] = (APP/"payload"/"chs-entry.exe").read_bytes()
        old = {}
        with tempfile.TemporaryDirectory(dir=game) as temp:
            staging = Path(temp) / STATE
            backup = staging / "backup"
            backup.mkdir(parents=True)
            for name in patch:
                target = game/name
                engine.launch_lab.validate_local(target)
                old[name] = None
                if target.exists():
                    original = target.read_bytes()
                    (backup/name).write_bytes(original)
                    old[name] = sha(original)
            shutil.copytree(APP, staging/"app")
            data = {"original":old,"patched":{n:sha(v) for n,v in patch.items()}}
            (staging/"record.json").write_text(json.dumps(data),encoding="ascii")
            staging.rename(state)
        try:
            for name, content in patch.items():
                atomic(game/name,content)
        except BaseException:
            restore(game,p,data)
            raise
    print("安装完成。请双击游戏目录内的 " + BAT)


def restore(game,p,data):
    state,record = paths(game)
    todo = []
    for name in managed(game,p):
        target = game/name
        engine.launch_lab.validate_local(target)
        orig = data["original"][name]
        current = engine.digest(target) if target.exists() else None
        if current == orig:
            continue
        if current != data["patched"][name]:
            raise ValueError("安装后文件已变化，已保留文件和备份：" + name)
        content = None if orig is None else (state/"backup"/name).read_bytes()
        if content is not None and sha(content)!=orig:
            raise ValueError("备份校验失败：" + name)
        todo.append((target,content))
    for target,content in todo:
        if content is None: target.unlink()
        else: atomic(target,content)
    if state.resolve() != game / STATE: raise ValueError("异常补丁目录")
    shutil.rmtree(state)


def uninstall(game):
    _,p=engine.identify(game)
    state,record=paths(game)
    if not state.exists():
        print("此目录未安装本管理器的补丁。")
        return
    with lock(game):
        restore(game,p,load_record(record, game, p))
    print("卸载完成，普通存档和回跳历史已保留。")


def launch(game):
    _,p=engine.identify(game)
    state,record=paths(game)
    with lock(game):
        layout = check_installation(game, p, record)
        engine.launch_lab.GAME=game
        engine.launch_lab.ENGINE=game/p.executable
        engine.launch_lab.LOADER=game/(original_chs(p) if p.chs_files else p.loader)
        print("游戏运行期间请保留此窗口，退出游戏后可关闭。",flush=True)
        engine.serve_memory(layout)


def main():
    if len(sys.argv)==3:
        commands={"install":install,"uninstall":uninstall,"launch":launch}
        commands[sys.argv[1]](Path(sys.argv[2]).resolve(strict=True))
        return
    game=Path(os.environ["FVP_PLAYER_ENTRY"]).resolve().parent
    try: detected=engine.identify(game)[0]
    except ValueError as exc: detected=str(exc)
    print("FVP 文本回跳管理器\n当前目录：",game,"\n识别结果：",detected)
    print("1  自动安装到当前目录\n2  手动输入目录安装\n3  手动卸载\n0  退出")
    choice=input("请选择：").strip()
    if choice=="0": return
    if choice not in ("1","2","3"): raise ValueError("无效选项。")
    if choice!="1":
        path=input("输入游戏目录（直接回车使用当前目录）：").strip().strip('"')
        if path: game=Path(path).resolve(strict=True)
    (uninstall if choice=="3" else install)(game)


if __name__=="__main__":
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    try: main()
    except (OSError, ValueError, KeyError) as exc:
        print("操作未完成：",exc)
        # The CHS entry creates its own console, which would close immediately.
        if sys.argv[1:] == ["launch", "."] and sys.stdin.isatty() and sys.stdout.isatty():
            with contextlib.suppress(EOFError):
                input("按回车键关闭窗口。")
        sys.exit(1)
