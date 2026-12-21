"""HCB compatibility checks. Offsets are half-open and relative to file start."""
import hashlib
import struct
import rewind_spec as spec
from rewind_layout import FIXED, resolve

SECTIONS = ("对话代码", "历史窗口代码", "作品及系统调用元数据")
# Each profile ends with its metadata range, starting at the HCB code boundary.
LAYOUTS = {
    ".Hoshimemo_HD.hcb": (
        (0x4f43e, 0x4fd68, "9f6ea97f5a8830fdfa66ff4f5a6d185f8fd980c6247ce06b653d53da79f1e3ea"),
        (0x80279, 0x80976, "dbe430a73b2324a6aba8339b72fb898d78353d1d27c161cca4f95efc1d217b86"),
        (0x467156, 0x467972, "53638d0103cf6f22fe47de2fd1f9ec8aa221c211b294c51f570a18ba624a747d"),
    ),
    ".HoshimemoEH_HD.hcb": (
        (0x548b8, 0x551e2, "2f3a9df8f3f5c119b36b70636e37cff568de453983adc1dac65ba79a9811075c"),
        (0x85dfa, 0x864f7, "dec0471bc998038c26cd7a4db2b0dcee97ae09642c211da55dcd2f70fc1dee6d"),
        (0x1b4f2b, 0x1b573a, "e33fd16421aa7ffe880b471b81c409f2c861466be1c309228b8714f153e0a622"),
    ),
    ".iroseka.hcb": (
        (0x3a303, 0x3ac34, "1a183431f4979c6d5e18aa00cf677c92cd7bbc14366cd9ec32602d7d8963a2dd"),
        (0x68e0f, 0x6950c, "480f413baa1febd784da78d2806555560c84f79be6bde854393bb8b4d001bdb5"),
        (0x413445, 0x413c52, "8a7f19f5aa859b83b61b796fd1f30ac357d0d8257fdaf25925d04e3af91cc315"),
    ),
    ".irohika.hcb": (
        (0x44462, 0x44dae, "507df8189977299187e8c52f96702f812a8280b8714c9172e680c780ef779d02"),
        (0x79417, 0x79b14, "5966f99ee60c82aec5aca015b805bb305513d0d6945304a7f096839f4285acc0"),
        (0x38459f, 0x384dac, "01a0f906623f90f37e1641453aa9c859d22ee9854f87d4d92551b355ee18c579"),
    ),
    ".akaseka.hcb": (
        (0x493de, 0x49e26, "298c38c96245a2a6ca99ccd30b757a1014beac822f806b4e4d766371b4285fa3"),
        (0x79c65, 0x7a362, "8c3af32f331a6113d5045da3ccfee8ef92da34039f7950b6941b8b2e91e96e0c"),
        (0x15789e, 0x1580a9, "a7cb6e08fbd4ee3edaae695f636a82b57da6e59b515d24b100aad976e7e1e383"),
    ),
    "WhiteEternity.hcb": (
        (0x5c2bf, 0x5cc73, "fb14ae2d88cab34f3df547be8077c610388199b553b4678f29f20f0732bc65b5"),
        (0x9f375, 0x9fa72, "62b35ab5a8296d82ac4db78c433a3deda9107033ae9c4660fa8264a7c8f55d2c"),
        (0x4fd1b1, 0x4fd9bb, "2fa5394b1ec641459796760e993f5b3f897e48ef40641550cce49a58e58f2400"),
    ),
    "AstralAirFinale.hcb": (
        (0x72775, 0x73129, "9dd4e4721b11ded39f8d611c67868bdf3f7156536319b53061ebf1c693886298"),
        (0xbd56c, 0xbdc69, "276157e0980d92f35544b97a05f47e483ab4765e3f8497b4661b74005b6173b7"),
        (0x2344bf, 0x234cd1, "570edf74adcfd37341e674d9a8063791f78f3548a172870305ad46f50bd51816"),
    ),
}

# Known alternate scripts sometimes renamed to .hcb by players.
CHB = {
    "f4885f81165176e7b7103876e7c3af70be2223f6b216377e68497312e336b5c0": "WhiteEternity-CN.chb",
    "18786447b409a2f9ee623eab5ece036e4fe78868b4cca22938a831cdf589d46d": "AstralAir_FHD_Finale-CN.chb",
}


def read_asset(path, kind, hint):
    try:
        return path.read_bytes()
    except OSError as exc:
        reason = "缺少文件" if isinstance(exc, FileNotFoundError) else f"读取失败（{exc.strerror}）"
        raise ValueError(f"{kind} {path.name} {reason}。{hint}") from exc


def companion(path):
    side = path.with_name(path.name + ".rfvp-rewind.json")
    try:
        return spec.load_file(side) if side.exists() else None
    except (ValueError, OSError, RecursionError):
        return {}


def check_companion(data, raw, name, layout):
    # Sidecars are optional. The DLL only receives the independently resolved
    # packet. No external address or version can bypass the engine checks.
    if data is None:
        return
    try:
        game = spec.check_ordinary(data, raw, name, layout.anchors)
    except ValueError:
        print(f"{name} 回跳说明不匹配，已按实际脚本校验。", flush=True)
    else:
        print(f"{name} {spec.SCHEMA} {game} {data['script_version']} OK", flush=True)


def script_rewind(data, raw, name, ranges, actual):
    """Diagnose a verified script-rewind conflict. Never execute this projection."""
    if not data or data.get("schema") != spec.SCHEMA or data.get("kind") != "hcb":
        return False
    try:
        start, length = data["start"], data["length"]
        if (type(start) is not int or type(length) is not int or data["hash"] != actual
                or not (4 < start and 0 < length <= 65536 and start+length <= len(raw))
                or data["size"] != len(raw)-length or len(data["edits"]) not in (9, 11, 12, 13)):
            return False
        end = start + length
        table, = struct.unpack_from("<I", raw)
        if end not in (len(raw), table) or spec.digest(raw[start:end]) != data["block_sha256"]:
            return False
        plain = bytearray(raw[:start] + raw[end:])
        if end == table:
            struct.pack_into("<I", plain, 0, start)
        previous, targets, proof = 4, [], bytearray()
        for pc, text in data["edits"]:
            native = bytes.fromhex(text)
            if (type(pc) is not int or len(native) not in (5, 6, 8)
                    or not previous <= pc <= min(start, table)-len(native) or raw[pc] != 6):
                return False
            dest, = struct.unpack_from("<I", raw, pc+1)
            if not start <= dest < end:
                return False
            previous = pc + len(native)
            plain[pc:previous] = native
            targets.append([pc, dest])
            proof.extend(struct.pack("<IB", pc, len(native)) + native)
        original = spec.digest(plain)
        if (data["targets"] != targets or spec.digest(proof) != data["native_sha256"]
                or original != data["original"]):
            return False
        game = spec.identity(plain, original)
        if not game or game["file"] != name:
            return False
        layout = resolve(plain, name, ranges)
        fields = spec.fields(plain, game, original, layout.anchors)
        return all(data[k] == v for k, v in fields.items())
    except (KeyError, TypeError, ValueError, struct.error):
        return False


def require_script(path, name, expected):
    """Accept the pinned file or an equivalent layout for the selected game only."""
    ranges = LAYOUTS.get(name)
    if name.startswith("."):
        hint = "请检查汉化是否完整，文件名开头的点不能省略。"
    elif ranges:
        hint = "请核对本作 FHD 的 CHS 移植汉化和原 HCB，勿将 -CN.chb 改名。"
    else:
        hint = "请恢复对应版本的原版 HCB，中文脚本应另存为带前导点的文件。"
    raw = read_asset(path, "脚本", hint)
    actual = hashlib.sha256(raw).hexdigest()
    if ranges and name in FIXED:
        data = companion(path)
        try:
            layout = resolve(raw, name, ranges)
        except ValueError as error:
            if script_rewind(data, raw, name, ranges, actual):
                raise ValueError(f"{name} 已安装 HCB 脚本回跳（{data['game']}）。"
                                 "请先用原管理器卸载脚本回跳并恢复普通版，再安装引擎回跳。"
                                 "仅删除 JSON 无法恢复脚本。") from None
            failure = str(error)
        else:
            check_companion(data, raw, name, layout)
            return layout
    elif actual == expected:
        return
    if actual in CHB:
        reason = f"内容为 {CHB[actual]}，改名无法转换脚本"
    elif not ranges:
        reason = "原版脚本需要完整匹配"
    else:
        boundary, minimum, _ = ranges[-1]
        offset = int.from_bytes(raw[:4], "little")
        if len(raw) < 4:
            reason = "文件头不完整"
        elif offset != boundary:
            reason = f"代码段边界不同（实际 {offset:#x}，旧版参考 {boundary:#x}）"
        elif len(raw) < minimum:
            reason = f"元数据不完整（至少需要 {minimum} 字节）"
        else:
            for label, (start, end, signature) in zip(SECTIONS, ranges, strict=True):
                if hashlib.sha256(raw[start:end]).hexdigest() != signature:
                    reason = f"{label}不匹配（{start:#x} 至 {end - 1:#x}）"
                    break
            else:
                if name not in FIXED:
                    return
                reason = "无法确认回跳指令边界"
    if ranges and name in FIXED:
        reason += f"。动态识别失败（{failure}）"
    raise ValueError(f"脚本 {path.name} 未通过校验，{reason}。{hint}\n"
                     f"文件大小 {len(raw)} 字节，实际 SHA-256 {actual}\n"
                     f"参考文件 SHA-256 {expected}。反馈时请附汉化版本和完整提示。")


def accepts_script(path, name, expected):
    try:
        require_script(path, name, expected)
    except ValueError:
        return False
    return True
