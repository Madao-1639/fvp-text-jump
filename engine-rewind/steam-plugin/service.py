"""Private snapshot service for a single HoshiMemo CN HD Port session."""
import ctypes as c
import hashlib
from ctypes import wintypes as w
from multiprocessing.connection import Client, Listener
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import _winapi

from rewind_store import RewindStore
from save_history import SaveHistory
from service_api import serve_memory_request
from script_layout import LAYOUTS, check_companion, companion
from rewind_spec import check_ordinary, load_file
from rewind_layout import resolve

STEAM_RANGES = (*LAYOUTS[".Hoshimemo_HD.hcb"][:2],
                (0x467156, 0x467972, "72364bced17de70e084b72469d7ce02dc1d3fac3a79836518da0f759be7fa573"))

kernel = c.WinDLL("kernel32", use_last_error=True)
kernel.OpenEventW.restype = w.HANDLE
kernel.OpenEventW.argtypes = (w.DWORD, w.BOOL, w.LPCWSTR)
kernel.SetEvent.argtypes = (w.HANDLE,)
kernel.GetNamedPipeClientProcessId.argtypes = (w.HANDLE, c.POINTER(w.ULONG))


def special_folder(csidl):
    path = c.create_unicode_buffer(260)
    if c.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, path) or not path.value:
        raise OSError("Windows profile folder is unavailable")
    return Path(path.value)


def read_layout():
    script = Path(__file__).resolve().parents[2] / "scn.hcb"
    with script.open("rb") as stream:
        raw = stream.read(4787587)
    if hashlib.sha256(raw).hexdigest() != "6c9d8c50f2fa59dbfe9180528aa9e21bccac163979b99f7f5a8e86f1870fb98e":
        raise ValueError("Steam HCB changed after plugin initialization")
    # Same code layout as retail. Use the Steam-specific metadata digest.
    layout = resolve(raw, "scn.hcb", STEAM_RANGES)
    # The DLL pins this private package declaration and checks the actual
    # host ABI. An optional sidecar in the game folder has no such authority.
    declaration = load_file(Path(__file__).with_name("rewind.json"))
    check_ordinary(declaration, raw, "scn.hcb", layout.anchors)
    check_companion(companion(script), raw, "scn.hcb", layout)
    return layout.packet()


def directories():
    # Only this Chinese HD build uses this history namespace. The native game
    # keeps its own slots in Documents; the extension never writes to them.
    root = special_folder(5) / "FAVORITE" / "Hoshizora no Memoria HD"
    state = special_folder(28) / "FVP-Text-Jump" / "Steam-715580" / "zh-CN" / "6c9d8c50"
    return root, state


class SteamHistory(SaveHistory):
    def path(self, raw, slot):
        path = super().path(raw, slot)
        if path.parent != self.game / "save":
            raise ValueError("Unexpected Steam save directory")
        return path


def run(session, parent):
    if not re.fullmatch(r"[0-9a-f]{32}", session) or parent != os.getppid():
        raise ValueError("Invalid host session")
    host = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, parent)
    ready = kernel.OpenEventW(2, False, "Local\\FvpReady-" + session)
    cancel = kernel.OpenEventW(_winapi.SYNCHRONIZE, False, "Local\\FvpCancel-" + session)
    if not ready or not cancel:
        raise OSError("Missing host events")
    pipe = r"\\.\pipe\FvpSteam-" + session
    stopping = threading.Event()

    def watch():
        _winapi.WaitForMultipleObjects([host, cancel], False, _winapi.INFINITE)
        stopping.set()
        try:
            with Client(pipe, family="AF_PIPE"):
                pass  # Wake accept() after game exit, including failed PostInit.
        except OSError:
            pass

    layout = read_layout()
    game, state = directories()
    state.mkdir(parents=True, exist_ok=True)
    store = RewindStore(":memory:", count_limit=None)
    try:
        history = SteamHistory(store, game, history_dir=state)
        with Listener(pipe, family="AF_PIPE") as listener:
            threading.Thread(target=watch, daemon=True).start()
            if not kernel.SetEvent(ready):
                raise OSError("Cannot notify host")
            while not stopping.is_set():
                with listener.accept() as connection:
                    if stopping.is_set():
                        break
                    pid = w.ULONG()
                    if (not kernel.GetNamedPipeClientProcessId(connection.fileno(), c.byref(pid))
                            or pid.value != parent):
                        continue
                    try:
                        serve_memory_request(store, connection, history, layout)
                    except (EOFError, OSError, ValueError, sqlite3.Error):
                        # No script strings, previews or raw snapshots in logs.
                        # A failed request closes the pipe without a success ack.
                        continue
    finally:
        store.close()


if __name__ == "__main__":
    run(sys.argv[1], int(sys.argv[2]))
