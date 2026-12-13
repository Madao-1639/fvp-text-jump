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


def profile(game):
    hits = [(k,p) for k,p in engine.PROFILES.items() if (game / p.executable).is_file()]
    if len(hits) != 1:
        raise ValueError("请选择包含单个受支持 HD 游戏 EXE 的目录。")
    return hits[0]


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


def install(game):
    key, p = profile(game)
    state, record = paths(game)
    with lock(game):
        if record.exists():
            data = json.loads(record.read_text())
            if all((game/n).is_file() and engine.digest(game/n)==data["patched"][n] for n in managed(game,p)):
                print("已安装。请从汉化启动脚本进入游戏。")
                return
            raise ValueError("检测到未完成的安装或文件变动，请先选择卸载以恢复原文件。")
        if state.exists():
            raise ValueError("补丁目录已存在，请检查：" + str(state))
        if engine.digest(game/p.executable) != p.executable_hash:
            raise ValueError("引擎版本不匹配。")
        for name,expected in p.scripts.items():
            if not engine.accepts_script(game/name,name,expected):
                raise ValueError("历史窗口脚本布局不匹配：" + name)
        for name, expected in p.components.items():
            if engine.digest(game/name) != expected:
                raise ValueError("汉化启动组件版本不匹配：" + name)
        exe,_ = engine.edition_imports((game/p.executable).read_bytes(),engine.MEMORY_SWAPS,engine.MEMORY_STDCALL)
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
    _,p=profile(game)
    state,record=paths(game)
    if not record.is_file():
        print("此目录未安装本管理器的补丁。")
        return
    with lock(game):
        restore(game,p,json.loads(record.read_text()))
    print("卸载完成，普通存档和回跳历史已保留。")


def launch(game):
    _,p=profile(game)
    state,record=paths(game)
    with lock(game):
        hashes=json.loads(record.read_text())["patched"]
        for n in managed(game,p):
            if engine.digest(game/n)!=hashes[n]: raise ValueError("已安装文件变化：" + n)
        if p.chs_files:
            for name, expected in {**p.components, **p.scripts}.items():
                if name == p.loader:
                    name = original_chs(p)
                if engine.digest(game/name) != expected:
                    raise ValueError("CHS file changed: " + name)
        engine.launch_lab.GAME=game
        engine.launch_lab.ENGINE=game/p.executable
        engine.launch_lab.LOADER=game/(original_chs(p) if p.chs_files else p.loader)
        print("游戏运行期间请保留此窗口，退出游戏后可关闭。",flush=True)
        engine.serve_memory()


def main():
    if len(sys.argv)==3:
        commands={"install":install,"uninstall":uninstall,"launch":launch}
        commands[sys.argv[1]](Path(sys.argv[2]).resolve(strict=True))
        return
    game=Path(os.environ["FVP_PLAYER_ENTRY"]).resolve().parent
    try: detected=profile(game)[0]
    except ValueError: detected="未检测到支持的游戏"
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
        sys.exit(1)
