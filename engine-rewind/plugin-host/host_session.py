"""Launch the existing CN loader and keep its plugins alive until the engine exits."""
from contextlib import ExitStack, contextmanager
from multiprocessing.connection import Listener, Client
from pathlib import Path
import _winapi
import os
import sqlite3
import tempfile
import threading

import engine_lab as engine
from player import atomic


def representable(path):
    return str(path).encode("cp932", "replace").decode("cp932") == str(path)


@contextmanager
def chs_path(game):
    """LocaleEmulator uses CP932 even when Windows and the host are Unicode.
    Only the launcher sees an alias. Database keys use the real directory."""
    if representable(game):
        yield game
        return
    parent = Path(tempfile.gettempdir()).resolve(strict=True)
    if not representable(parent):
        parent = Path(_winapi.GetShortPathName(str(parent)))
    if not representable(parent) or len(str(parent).encode("cp932", "replace")) > 184:
        raise ValueError("E23 白永 CHS 无法表示游戏和临时目录的路径，请改用较短的英文路径。")
    folder = Path(tempfile.mkdtemp(prefix="FvpCHS-", dir=parent))
    alias = folder/"game"
    try:
        _winapi.CreateJunction(str(game), str(alias))
        if not alias.is_junction() or alias.resolve(strict=True) != game:
            raise ValueError("E23 无法核验 CHS 临时路径，已停止启动。")
        print("已为 CHS 启动器创建临时路径，存档仍在原目录。", flush=True)
        yield alias
    finally:
        # Never traverse or recursively delete a reparse point.
        if alias.is_junction() and alias.resolve() == game:
            alias.rmdir()
        if not os.path.lexists(alias):
            folder.rmdir()


def restore_config(path, generated, original):
    # The legacy HD launcher caches an absolute EXE path. Only undo our
    # own cache write. Leave later changes made by the loader or user alone.
    engine.launch_lab.validate_local(path)
    if path.is_file() and path.read_bytes() == generated:
        if original is None:
            path.unlink()
        else:
            atomic(path, original)


def run(game, profile, plugins, layout, *, start=None, timeout=60):
    launcher = engine.launch_lab
    launcher.GAME, launcher.STATE = game, game/".rwbench"
    launcher.ENGINE, launcher.LOADER = game/profile.executable, game/profile.loader
    for path in (game/"FVPLOG.ini", launcher.STATE/"chunks", launcher.STATE/"history.sqlite3"):
        launcher.validate_local(path)
    plan = ";".join(f"{p['id']}:{p['sha256']}" for p in plugins)
    session = os.urandom(16).hex()
    status = rf"\\.\pipe\fvp-host-{session}"
    snapshots = rf"\\.\pipe\fvp-engine-rewind-{session}" if layout else None
    connected = threading.Event()
    done = threading.Event()
    messages = []

    def watch(listener):
        try:
            with listener.accept() as connection:
                connected.set()
                while True:
                    message = connection.recv_bytes(192).decode("ascii", "replace")
                    if len(messages) < 128:
                        messages.append(message)
                    print("[FVP] " + message, flush=True)
        except (EOFError, OSError):
            pass
        finally:
            done.set()
            if snapshots:
                try:
                    with Client(snapshots, family="AF_PIPE"):
                        pass
                except OSError:
                    pass

    with ExitStack() as stack:
        if profile.chs_files:
            launcher.GAME = stack.enter_context(chs_path(game))
            launcher.ENGINE = launcher.GAME/profile.executable
            launcher.LOADER = launcher.GAME/profile.loader
        else:
            config = game/"FVPLOG.ini"
            original = config.read_bytes() if config.exists() else None
            stack.callback(restore_config, config, launcher.launcher_cache(launcher.ENGINE), original)
        if snapshots:
            live = engine.RewindStore(":memory:", count_limit=None)
            stack.callback(live.close)
            history = engine.SaveHistory(live, game)
            server = stack.enter_context(Listener(snapshots, family="AF_PIPE"))
        listener = stack.enter_context(Listener(status, family="AF_PIPE"))
        watcher = threading.Thread(target=watch, args=(listener,), daemon=True)
        watcher.start()
        print("正在启动。请保留此窗口，游戏退出后服务会自动结束。", flush=True)
        process = (start or launcher.launch)("chunks", snapshots, layout=layout,
                                              plugin_session=(session, plan))
        try:
            if not connected.wait(timeout):
                raise ValueError("E20 未收到宿主连接。请退出游戏，检查汉化启动器和引擎版本。"
                                 "白永 CHS 请核对路径和日文转区组件。")
            if not snapshots:
                done.wait()
            else:
                while not done.is_set():
                    with server.accept() as connection:
                        if done.is_set():
                            break
                        try:
                            engine.serve_memory_request(live, connection, history)
                        except (OSError, EOFError, ValueError, sqlite3.Error) as error:
                            print("回跳请求未完成", type(error).__name__, flush=True)
        finally:
            process.poll()
        if "host ready" not in messages:
            raise ValueError("E21 宿主初始化未完成。请核对上方错误和插件版本。")
        skipped = [p["id"] for p in plugins if p["id"]+" ready" not in messages]
        if skipped:
            raise ValueError("E22 本次未启用 " + "、".join(skipped) + "。其他插件独立运行。")
    return messages
