"""Manage the seven-game plugin host. No automatic DLL discovery or script writes."""
import json
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile

APP = Path(__file__).resolve().parent
sys.path.insert(0, str(APP))
import player
import engine_lab as engine
import host_session
import rewind_spec
from prepare_game import image_layout

STATE = ".fvp-host"
DLL = "RWBench.dll"
START = "FVP-Start.cmd"
MANAGE = "FVP-Plugins.cmd"
JUMP = "Text-Jump"
KEY = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,31}")
HASH = re.compile(r"[a-f0-9]{64}")
SCHEMA = "fvp-host/1"
LIMIT = 16
local = engine.launch_lab.validate_local


def entry(command):
    return (f'@echo off\r\nsetlocal DisableDelayedExpansion\r\n'
            f'"%~dp0{STATE}\\app\\runtime\\python.exe" -B "%~dp0{STATE}\\app\\host_manager.py" '
            f'{command} "%~dp0."\r\nif errorlevel 1 pause\r\n').encode("ascii")


def encode(obj):
    return (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode("ascii")


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 含重复字段。")
    return obj


def read(path, limit=65536):
    local(path)
    with path.open("rb") as stream:
        data = stream.read(limit+1)
    if len(data) > limit:
        raise ValueError("文件过大 " + path.name)
    return data


def metadata(path):
    try:
        return json.loads(read(path).decode("utf-8"), object_pairs_hook=unique)
    except (ValueError, RecursionError) as exc:
        raise ValueError("无法读取 " + path.name + "，请检查备份。") from exc


def manifest(data, key):
    expected = {"id", "version", "interface", "abi_version", "arch", "games", "sha256"}
    if (not isinstance(data, dict) or set(data) != expected or
            not all(isinstance(data[s], str) for s in expected-{"games", "abi_version"}) or
            not KEY.fullmatch(data["id"]) or Path(data["id"]).is_reserved() or
            (data["id"].lower() == JUMP.lower() and data["id"] != JUMP) or data["interface"] != "FvpPlugin" or
            type(data["abi_version"]) is not int or data["abi_version"] != 1 or data["arch"] != "x86" or
            not re.fullmatch(r"[A-Za-z0-9.+_-]{1,48}", data["version"]) or
            not HASH.fullmatch(data["sha256"]) or not isinstance(data["games"], list) or
            any(not isinstance(k, str) or k not in engine.PROFILES for k in data["games"]) or
            key not in data["games"] or len(set(data["games"])) != len(data["games"])):
        raise ValueError("E03 插件清单无效，或不支持当前作品与 FvpPlugin x86 接口版本 1。")
    return data


def inspect_binary(data, meta):
    if player.sha(data) != meta["sha256"]:
        raise ValueError("E04 插件摘要不匹配，请重新解压可信的完整插件包。")
    try:
        opt, u32, off = image_layout(data)
        table = off(u32(opt+96))
        count = u32(table+24)
        names = off(u32(table+32))
        if (not data.startswith(b"MZ") or not data[opt-1] & 0x20 or
                not 1 <= count <= 2048 or not any(
                    data.startswith(b"FvpPlugin_Init\0", off(u32(names+4*i))) for i in range(count))):
            raise ValueError
    except (ValueError, IndexError, StopIteration, struct.error) as exc:
        raise ValueError("E05 需要带 FvpPlugin_Init 入口的 32 位 FVP 插件。") from exc


def module_path(state, name):
    return state/"plugins"/(name+".plugin.dll")


def package(source, key):
    if source.name == "plugin.json":
        source = source.parent
    source = source.absolute()
    local(source)
    data = manifest(metadata(source/"plugin.json"), key)
    raw = read(source/(data["id"]+".plugin.dll"), 32 << 20)
    inspect_binary(raw, data)
    return data, raw


def plugins(state, key):
    local(state/"plugins")
    data = metadata(state/"plugins.json")
    if not isinstance(data, dict) or len(data) > LIMIT or len(set(n.lower() for n in data)) != len(data):
        raise ValueError("E06 插件列表无效。")
    for name, item in data.items():
        if (not isinstance(item, dict) or set(item) != {"enabled", "manifest"} or
                type(item["enabled"]) is not bool or manifest(item["manifest"], key)["id"] != name):
            raise ValueError("E06 插件记录损坏，请保留插件目录。")
    return data


def file_set(path):
    files = {}

    def fail(error):
        raise error

    for root, folders, names in os.walk(path, onerror=fail):
        for part in [*folders, *names]:
            item = Path(root)/part
            local(item)
            if item.is_file():
                files[item.relative_to(path).as_posix()] = engine.digest(item)
    return files


def host_files(profile, original, host):
    exe, _ = engine.edition_imports(original, engine.MEMORY_SWAPS, engine.MEMORY_STDCALL)
    return {DLL: host, START: entry("launch"), MANAGE: entry("menu"), profile.executable: exe}


def verify_host(game, key, profile, *, restoring=False):
    state = game/STATE
    local(state)
    if not state.is_dir():
        raise ValueError("E01 尚未安装宿主。请先从解压目录运行 FVP-Plugin-Host.cmd。")
    record = metadata(state/"record.json")
    if not isinstance(record, dict) or record.get("schema") != SCHEMA or record.get("game") != key:
        raise ValueError("E01 宿主记录或作品不匹配，请保留目录和备份。")
    local(state/"app")
    original = engine.require_engine(state/"engine.original", profile)
    host = read(state/"app"/DLL, 1 << 20)
    files = host_files(profile, original, host)
    if (file_set(state/"app") != record.get("app") or
            record.get("files") != {n: player.sha(raw) for n, raw in files.items()}):
        raise ValueError("E02 宿主文件已变化，请检查备份和安装目录。")
    for name, data in files.items():
        path = game/name
        local(path)
        if restoring and not path.exists() and name != profile.executable:
            continue
        if restoring and name == profile.executable and engine.digest(path) == profile.executable_hash:
            continue
        engine.require_file(path, player.sha(data), "宿主文件", "请先检查文件变化，保留备份。")
    return original, files


def install(game, key, p, default=True):
    state = game/STATE
    local(state)
    if state.exists():
        verify_host(game, key, p)
        plugins(state, key)
        print("已安装，保留现有插件版本和启用状态。")
        return
    if os.path.lexists(game/player.STATE) or any(os.path.lexists(game/n) for n in (DLL, START, MANAGE)):
        raise ValueError("E01 检测到旧回跳管理器或同名文件。请先用原管理器卸载，勿直接覆盖。")
    original = engine.require_engine(game/p.executable, p)
    if len(str(game).encode("mbcs")) >= 220:
        raise ValueError("E01 游戏路径过长，请使用较短的本地路径。")
    engine.require_components(game, p)
    registry = {}
    if default:
        engine.require_assets(game, p)
        meta, raw = package(APP.parent/"plugins"/JUMP, key)
        if meta["id"] != JUMP:
            raise ValueError("缺少正确的 Text-Jump 插件。")
        registry[JUMP] = dict(enabled=True, manifest=meta)
    files = host_files(p, original, read(APP/DLL, 1 << 20))
    with tempfile.TemporaryDirectory(dir=game) as temp:
        staged = Path(temp)/STATE
        (staged/"plugins").mkdir(parents=True)
        if default:
            module_path(staged, JUMP).write_bytes(raw)
        (staged/"plugins.json").write_bytes(encode(registry))
        (staged/"engine.original").write_bytes(original)
        shutil.copytree(APP, staged/"app", ignore=shutil.ignore_patterns("__pycache__"))
        record = dict(schema=SCHEMA, game=key, app=file_set(staged/"app"),
                      files={n: player.sha(raw) for n, raw in files.items()})
        (staged/"record.json").write_bytes(encode(record))
        staged.rename(state)
    try:
        for name, data in files.items():
            if name == p.executable:
                engine.require_engine(game/name, p)
                player.atomic(game/name, data)
            else:
                with (game/name).open("xb") as f:
                    f.write(data)
        verify_host(game, key, p)
    except BaseException:
        uninstall(game, key, p)
        raise
    print("安装完成。使用 FVP-Start.cmd 启动，FVP-Plugins.cmd 管理插件。")


def uninstall(game, key, p):
    state = game/STATE
    if not state.exists():
        print("此目录未安装插件宿主。")
        return
    if APP.is_relative_to(state):
        raise ValueError("请退出并使用解压目录中的 FVP-Plugin-Host.cmd 卸载宿主。")
    original, files = verify_host(game, key, p, restoring=True)
    registry = plugins(state, key)
    known = {"app", "engine.original", "plugins", "record.json", "plugins.json"}
    if (any(item.name not in known for item in state.iterdir()) or
            any(item.is_dir() for item in (state/"plugins").iterdir()) or
            any(item.name not in {n+".plugin.dll" for n in registry} for item in (state/"plugins").iterdir())):
        raise ValueError("E07 发现额外文件，请先将自行添加的文件移出宿主目录。")
    for name, item in registry.items():
        path = module_path(state, name)
        local(path)
        if path.exists() and engine.digest(path) != item["manifest"]["sha256"]:
            raise ValueError("E07 保留已变化的插件文件，请先移出 " + path.name)
    # Restore first. A sharing violation on a running engine must not remove its host.
    player.atomic(game/p.executable, original)
    for name in files:
        if name != p.executable:
            (game/name).unlink(missing_ok=True)
    shutil.rmtree(state)
    print("已还原原引擎并卸载宿主。存档与回跳历史已保留。")


def manage(game, key, p, action, value):
    state = game/STATE
    registry = plugins(state, key)
    if action == "add":
        meta, raw = package(Path(value), key)
        name = meta["id"]
        if any(n.lower() == name.lower() and n != name for n in registry):
            raise ValueError("插件名称存在大小写冲突。")
        if name not in registry and len(registry) >= LIMIT:
            raise ValueError("请先移除不用的插件，最多可安装 16 个。")
    else:
        name = value
        if name not in registry:
            raise ValueError("未安装该插件，请先查看列表。")
    old = registry.get(name)
    path = module_path(state, name)
    local(path)
    prior = None
    if action == "disable":
        old["enabled"] = False
    else:
        if path.exists():
            if not old or engine.digest(path) != old["manifest"]["sha256"]:
                raise ValueError("E07 插件文件已被替换，请先自行备份移出。")
            prior = read(path, 32 << 20)
        if action == "remove":
            del registry[name]
        elif action == "add":
            registry[name] = dict(manifest=meta, enabled=old["enabled"] if old else True)
        elif action == "enable":
            if prior is None:
                raise ValueError("插件文件缺失，请重新添加。")
            inspect_binary(prior, old["manifest"])
            old["enabled"] = True
        else:
            raise ValueError("未知插件操作。")
        if name == JUMP and action != "remove" and registry[name]["enabled"]:
            engine.require_assets(game, p)
    if action == "add":
        player.atomic(path, raw)
    elif action == "remove":
        path.unlink(missing_ok=True)
    try:
        player.atomic(state/"plugins.json", encode(registry))
    except BaseException:
        if action in ("add", "remove"):
            if prior is None:
                path.unlink(missing_ok=True)
            else:
                player.atomic(path, prior)
        raise
    print(name, "已移除" if name not in registry else
          registry[name]["manifest"]["version"] + (" 已启用" if registry[name]["enabled"] else " 已停用"))


def plan(game, key, p, *, strict=False):
    state = game/STATE
    engine.require_components(game, p)
    items = plugins(state, key)
    enabled, layout = [], None
    # Set DPI awareness before any plugin creates user-interface objects.
    for name in sorted(items, key=lambda name: (name != "HighDPI", name)):
        if not items[name]["enabled"]:
            continue
        meta = items[name]["manifest"]
        try:
            inspect_binary(read(module_path(state, name), 32 << 20), meta)
            if name == JUMP:
                layout = engine.require_assets(game, p)
        except (ValueError, OSError) as error:
            if strict:
                raise
            print(f"本次跳过 {name}，其他插件继续运行。{error}", flush=True)
        else:
            enabled.append(meta)
    return enabled, layout


def describe(game, key, p, output):
    enabled, layout = plan(game, key, p, strict=True)
    if not layout:
        raise ValueError("请先启用 Text-Jump，再导出回跳兼容说明。")
    name = next(s for s in p.scripts if s.startswith(".") or p.chs_files)
    raw = (game/name).read_bytes()
    sha = rewind_spec.digest(raw)
    info = rewind_spec.identity(raw, sha)
    if not info or info["game"] != key:
        raise ValueError("当前脚本没有可确认的作品指纹，未导出说明。")
    plugin = next(m for m in enabled if m["id"] == JUMP)
    data = dict(schema=rewind_spec.SCHEMA, kind="plain", hash=sha, original=sha, size=len(raw),
                start=0, length=0, edits=[], targets=[],
                implementation=dict(id=JUMP, version=plugin["version"]),
                plugin=dict(interface="FvpPlugin", abi_version=1, arch="x86", host_version="0.1.0-preview.1"),
                **rewind_spec.fields(raw, info, sha, layout.anchors))
    rewind_spec.check_ordinary(data, raw, name, layout.anchors)
    if output.suffix.lower() != ".json":
        raise ValueError("请使用 .json 文件名。")
    with output.open("xb") as stream:
        stream.write(encode(data))
    print("已生成第三版回跳兼容说明", output)


def dispatch(game, action, value=None):
    key, p = engine.identify(game)
    print("当前作品", key)
    local(game/".rwbench"/"launch.lock")
    with player.lock(game):
        if action in ("install", "host-only"):
            return install(game, key, p, action == "install")
        if action == "uninstall":
            return uninstall(game, key, p)
        verify_host(game, key, p)
        if action == "describe" and value:
            return describe(game, key, p, Path(value))
        if action == "list":
            registry = plugins(game/STATE, key)
            for name, item in registry.items():
                print(name, item["manifest"]["version"], "启用" if item["enabled"] else "停用")
            if not registry:
                print("尚未安装插件。")
        elif action in ("check", "launch"):
            enabled, layout = plan(game, key, p, strict=action == "check")
            print("已核验的插件", "、".join(item["id"] for item in enabled) or "无", flush=True)
            if action == "launch":
                return host_session.run(game, p, enabled, layout)
        elif action in ("add", "enable", "disable", "remove") and value:
            return manage(game, key, p, action, value)
        else:
            raise ValueError("请检查管理命令、游戏路径及插件名。")


def prompt_game():
    print("FVP 七作插件宿主 · 开发预览")
    raw = input("输入或拖入游戏根目录（含引擎 EXE），直接回车取消 > ").strip().strip('"')
    return Path(raw).resolve(strict=True) if raw else None


def menu(game):
    installed = APP == game/STATE/"app"
    actions = {"1": "install", "2": "list", "3": "add", "4": "enable", "5": "disable",
               "6": "remove", "7": "check", "8": "host-only", "9": "uninstall"}
    while True:
        print("\n游戏目录", game)
        if not installed:
            print("1  安装宿主并启用文本回跳        8  仅安装宿主        9  卸载整个宿主")
        print("2  查看插件   3  添加或更新   4  启用   5  停用   6  移除   7  检查   0  退出")
        choice = input("请选择 > ").strip()
        if choice == "0":
            return
        action = actions.get(choice)
        if not action or (installed and choice in ("1", "8", "9")):
            print("无效选项。")
            continue
        value = None
        try:
            if action == "add":
                print("只安装可信来源的本机插件。插件拥有游戏进程的全部权限。")
                if not installed:
                    print("输入 Text-Jump、HighDPI、WindowFix 可选用包内插件。")
                value = input("输入插件目录或将 plugin.json 拖入此窗口 > ").strip().strip('"')
                if not installed and value in (JUMP, "HighDPI", "WindowFix"):
                    value = str(APP.parent/"plugins"/value)
                if not value:
                    continue
            elif action in ("enable", "disable", "remove"):
                dispatch(game, "list")
                value = input("输入插件名 > ").strip()
            elif action == "uninstall":
                if input("卸载宿主和全部已安装插件，保留存档与回跳历史。输入 Y 确认 > ").strip().upper() != "Y":
                    continue
            dispatch(game, action, value)
        except (ValueError, OSError) as error:
            print("操作未完成", error)


def main(args):
    if not args:
        game = prompt_game()
        if game:
            menu(game)
        return
    if len(args) not in (2, 3):
        raise ValueError("用法 FVP-Plugin-Host.cmd 命令 游戏目录 [插件名或插件目录]")
    game = Path(args[1]).resolve(strict=True)
    if args[0] == "menu":
        menu(game)
    else:
        dispatch(game, args[0], args[2] if len(args) == 3 else None)


if __name__ == "__main__":
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, EOFError, KeyboardInterrupt) as exc:
        print("操作未完成", exc)
        sys.exit(1)
