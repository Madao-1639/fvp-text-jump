"""Exercise the packaged x86 DLL from a test process, without starting a game."""
import ctypes as c
from pathlib import Path
import sys
from threading import Thread

LOG = c.CFUNCTYPE(None, c.c_int, c.c_char_p)


class Api(c.Structure):
    _fields_ = [("version", c.c_uint32), ("size", c.c_uint32), ("game", c.c_char_p),
                ("exe", c.c_char_p), ("script", c.c_char_p), ("base", c.c_size_t), ("log", LOG)]


def run(game, expected):
    assert c.sizeof(Api) == 28, "run with 32-bit Python"
    game = game.resolve()
    dll = c.CDLL(str(game / "plugin/FVP-Text-Jump.plugin.dll"))
    init = dll.HoshiPlugin_Init
    init.argtypes, init.restype = [c.POINTER(Api)], c.c_int
    post = dll.HoshiPlugin_PostInit
    post.argtypes, post.restype = [], None
    logs, result = [], []
    api = Api(1, 28, str(game).encode(), str(game / "HoshiMemo_HD.exe").encode(),
              str(game / "scn.hcb").encode(), 0x400000,
              LOG(lambda level, msg: logs.append((level, msg.decode()))))
    post()
    assert not logs and init(None) == 1
    api.version = 2
    assert init(c.byref(api)) == 1
    api.version, api.size = 1, 16
    assert init(c.byref(api)) == 1
    api.size = 28
    if expected == 3:
        api.game = b""
    if expected == 5:
        api.script = str(game / "wrong-name.hcb").encode()
    worker = Thread(target=lambda: result.append(init(c.byref(api))))
    worker.start()
    worker.join()
    assert result == [expected], (result, logs)
    assert init(c.byref(api)) == 2
    # A real PostInit must reject python.exe regardless of the supplied paths.
    post()
    assert logs[-1][1].startswith("E%02d " % (expected or 9)), logs
    previous = len(logs)
    post()
    assert len(logs) == previous
    print("Init result", expected, "and PostInit guard OK")


if __name__ == "__main__":
    run(Path(sys.argv[1]), int(sys.argv[2]))
