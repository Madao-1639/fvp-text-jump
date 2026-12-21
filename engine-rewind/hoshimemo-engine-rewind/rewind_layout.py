"""Recognise an FVP HD backlog by instruction boundaries, not string contents."""
from dataclasses import dataclass
from hashlib import sha256
from struct import Struct
from bisect import bisect_right

U16, U32 = Struct("<H"), Struct("<I")
PACKET = Struct("<11I")
ROW = bytes((12, 2, 15))
INPUT = bytes((20, 12, 2, 31, 3, 31, 0, 20, 12, 0, 31, 33, 7))
PRIM = bytes((20, 9, 34, 7))
COMMIT = bytes((8, 8, 3, 26, 0, 8, 21))
WIDTH = bytearray([1]) * 256
for width, ops in ((5, (2, 6, 7, 10, 13)), (3, (1, 3, 11, 15, 17, 21, 23)),
                   (2, (12, 16, 18, 22, 24))):
    for opcode in ops:
        WIDTH[opcode] = width


@dataclass(frozen=True)
class Layout:
    route: str
    globals: int
    hits: tuple
    click: int
    selected: int
    slots: int
    ages: int
    dialogue_row: int = 0

    @property
    def anchors(self):
        return self.dialogue_row, self.hits[0], self.click

    def packet(self):
        return PACKET.pack({"dynamic": 1, "fixed": 2}[self.route], self.globals,
                           *self.hits, self.click, self.selected, self.slots, self.ages)


def u16(raw, pc):
    return U16.unpack_from(raw, pc)[0]


def u32(raw, pc):
    return U32.unpack_from(raw, pc)[0]


def boundaries(raw, end):
    if end < 64 or end > 64 << 20 or end + 12 > len(raw):
        raise ValueError("脚本代码区边界无效")
    result = bytearray(end)
    pc = 4
    while pc < end:
        result[pc] = 1
        op = raw[pc]
        pc += 2 + raw[pc+1] if op == 14 else WIDTH[op]
    if pc != end:
        raise ValueError("脚本指令参数不完整")
    return result


def candidates(raw, at, prefix):
    pos = 4
    seen = 0
    while True:
        pos = raw.find(prefix, pos, len(at))
        if pos < 0 or pos+50 > len(at):
            return
        if at[pos]:
            seen += 1
            if seen > 1024:
                raise ValueError("候选指令过多")
            yield pos
        pos += 1


def branch(raw, at, pc):
    address = u32(raw, pc+1)
    if not (4 <= address < len(at) and at[address]):
        raise ValueError("分支目标未落在指令开头")
    if raw[pc] == 2 and raw[address] != 1:
        raise ValueError("函数入口不匹配")
    return address


def detect(raw, at, globals_count):
    """Mirror RFVP's HistorySet pair, commit, five PrimHit returns and InputGetDown."""
    rows = [i for i in candidates(raw, at, ROW)
            if raw[i+5:i+9] == bytes((3, 26, 0, 15))
            and raw[i+11:i+16] == bytes((3, 131, 0, 20, 21))]
    commits = list(candidates(raw, at, COMMIT))
    clicks = [i for i in candidates(raw, at, INPUT)
              if raw[i+17] == 15 and raw[i+20:i+24] == bytes((12, 1, 27, 17))
              and raw[i+26] == 17 and raw[i+45] == 2]
    hits = tuple(i for i in candidates(raw, at, PRIM)
                 if raw[i+8] == 12 and raw[i+9] < 5 and raw[i+10] == raw[i+13] == 17
                 and raw[i+16:i+19] == bytes((8, 35, 7))
                 and raw[i+23] == 12 and raw[i+25] == 21 and raw[i+28] == 6)
    if len(rows) != 2 or len(commits) != 1 or len(hits) != 5 or len(clicks) != 1:
        raise ValueError("无法唯一确认历史写入和点击位置")
    r, s = rows
    click = clicks[0]
    if not (s < commits[0] < hits[0] and hits[-1]+33 < click
            and raw[r:r+18] == raw[s:s+18] and raw[click-3:click] == bytes((3, 31, 0))
            and at[click-3] and raw[click+17] == 15 and raw[click+23] == 17):
        raise ValueError("历史写入或输入判断顺序不匹配")
    selected, slots, ages = u16(raw, click+18), u16(raw, click+24), u16(raw, hits[0]+14)
    ids = {selected, slots, ages}
    if len(ids) != 3 or min(ids) < 1 or max(ids) >= globals_count:
        raise ValueError("历史变量重复或越界")
    join = branch(raw, at, click+12)
    if not (click+50 <= join <= len(at)-10 and raw[join] == 6 and raw[join+5] == 15
            and u16(raw, join+6) == selected and raw[join+8:join+10] == bytes((12, 10))):
        raise ValueError("语音重播分支不匹配")
    end = branch(raw, at, hits[0]+28)
    if not hits[-1] < end < click:
        raise ValueError("历史窗口出口不匹配")
    for n, pc in enumerate(hits):
        if not (pc >= 11 and at[pc-7] and raw[pc-7:pc] == bytes((11, 212+n, 9, 9, 3, 76, 0))
                and raw[pc+9] == n and raw[pc+24] == n+1
                and u16(raw, pc+11) == slots and u16(raw, pc+14) == ages
                and u16(raw, pc+26) == selected and branch(raw, at, pc+28) == end
                and all(pc < branch(raw, at, pc+j) <= end for j in (3, 18))):
            raise ValueError("历史行号、变量或分支不一致")
    return r, Layout("dynamic", globals_count, hits, click, selected, slots, ages, r)


def padding(raw, hits):
    """Only an unconditional jump to the very next instruction is neutral."""
    extra = []
    for first, second in zip(hits, hits[1:]):
        if second - first > 4096:
            raise ValueError("历史行间距超出识别范围")
        pc = first + 33
        while pc < second - 7:
            if raw[pc] != 6 or u32(raw, pc+1) != pc+5:
                raise ValueError("行间包含无法确认的指令")
            extra.append(pc)
            pc += 5
        if pc != second - 7:
            raise ValueError("历史行指令重叠")
    return extra


def shape(raw, at, start, length, tables=(), gaps=()):
    """Pin opcodes, non-address operands and relative control flow. External
    destinations keep their identity and must still be valid instructions."""
    stop = start + length + len(gaps)*5
    if not (4 <= start < stop <= len(at) and at[start]):
        raise ValueError("无法定位代码区段")
    body = bytearray()
    external = {}
    pc = start
    while pc < stop:
        if pc in gaps:
            pc += 5
            continue
        op = raw[pc]
        width = 2 + raw[pc+1] if op == 14 else WIDTH[op]
        if pc+width > len(at):
            raise ValueError("指令不完整")
        if op in (2, 6, 7):
            dest = branch(raw, at, pc)
            if start <= dest < stop:
                if dest in gaps:
                    raise ValueError("分支落在行间填充位置")
                value = dest - start - 5 * bisect_right(gaps, dest)
            else:
                value = 0x80000000 | external.setdefault(dest, len(external))
            body.append(op)
            body.extend(U32.pack(value))
        elif op in (15, 17, 21, 23) and u16(raw, pc+1) in tables:
            body.append(op)
            body.extend(U16.pack(0xfff0 + tables.index(u16(raw, pc+1))))
        else:
            body.extend(raw[pc:pc+width])
        pc += width
    return sha256(body).hexdigest()


# These fallback PCs are used only with the edition's complete section hashes.
# The dynamic route uses the dialogue prefix length and structural digests.
FIXED = {
    ".Hoshimemo_HD.hcb": (0x805cc, 0x808e5, 976, 243),
    ".HoshimemoEH_HD.hcb": (0x8614d, 0x86466, 977, 243),
    ".iroseka.hcb": (0x69162, 0x6947b, 918, 243),
    ".irohika.hcb": (0x7976a, 0x79a83, 1030, 243),
    ".akaseka.hcb": (0x79fb8, 0x7a2d1, 1059, 385),
    "WhiteEternity.hcb": (0x9f6c8, 0x9f9e1, 0x4d3, 312),
    "AstralAirFinale.hcb": (0xbd8bf, 0xbdbd8, 0x517, 312),
    "scn.hcb": (0x805cc, 0x808e5, 976, 243),
}

# Content-derived fingerprints of the ordinary editions (no script payload).
# Each tuple pins dialogue, LOG and metadata excluding the relocated entry PC.
FINGERPRINTS = {
    ".Hoshimemo_HD.hcb": (
        "14210260a2477b74f1a9e84091a7d925d3aff67a589463c2afe2b0f99850a4d9",
        "daf1c87a93f512524c1d89507303e62af9ac7dc38d7883d266909d5d785802b9",
        "90e3422f86ce72ae2ab8456631325b1013e160c4c66bcfeabfb212dc27cbfbd7",
    ),
    ".HoshimemoEH_HD.hcb": (
        "62939f0b724e903ba15d2828d4e861e6c06beb52a1a7e2583a0526a429539037",
        "f8fe7bf75e826ea50ce54dbe8ae075b561fee3834afca67e6d2eafa27a761263",
        "525a6482f8644c7dc6034a679b060866dd873cfe9858afc4d9d8b299b584d04d",
    ),
    ".iroseka.hcb": (
        "272bf8ea06ff63cfd2672928cd7a8297bd5ef5f13276a88782b31f934bdae24c",
        "eeb175c4cb7c993fba5b1b7b8dc3dd0a89846aa1f8c19f5dd852823bdb322b40",
        "89f3e032ade6a17e9d34f318c46ae9e3c36b4b5361522c293af7b08d94f67462",
    ),
    ".irohika.hcb": (
        "558551199e3e57ae299ff743a75a2813d8a5b0e6b8249ca997501ef15945f219",
        "2d77ee57748f47cc151e9ac2ac649f33ac7b4945ddbd9155f53a408548a250e8",
        "d1f2b61092c7fc7c175c6944453dd3f026e6297cbe96f5ae72a73f1a4c02659c",
    ),
    ".akaseka.hcb": (
        "07d40c43f8e2f5c15822b18a97b32a639fc530a7fa9101a8fe91c8de896ac766",
        "7734b3a0369341514fd5cf97701d572091462daa793b466234cf1d8d64644b8b",
        "5ea82adcd1d300fbf30df333510fbfe4290b00731f26c704a9a95ecc63e6367b",
    ),
    "WhiteEternity.hcb": (
        "9e02b5722a161649c19de118a4522af3408c5a86a0129549d79e9719401983fd",
        "5338096584da32cbb0ce9f081465fc5ac68d234187a065e7ceeb1f3606f5c22f",
        "2e9f09c7b44211bc587e65da146c9dea9a2d2531fc5e0dc7f24ac7e9c8ad4092",
    ),
    "AstralAirFinale.hcb": (
        "4046ef49cefa46633d34190afa15561ed4ebe568da249ae8152698fe183d0669",
        "1f3708ec3f30eb1af0827759fcfbb09878c6ba6f29fe290a9de4c98509a3cce7",
        "c65cb43e9b6d490cffc4ee4f05de04fe234e3694a719de45d5896f7eb3435986",
    ),
    "scn.hcb": (
        "14210260a2477b74f1a9e84091a7d925d3aff67a589463c2afe2b0f99850a4d9",
        "daf1c87a93f512524c1d89507303e62af9ac7dc38d7883d266909d5d785802b9",
        "f59994f00d5f7994ed766d2e27e986a4f457f47fd9019d20ae69dde3bd554fbb",
    ),
}


def resolve(raw, name, ranges):
    if len(raw) < 4:
        raise ValueError("文件头不完整")
    dialogue, history, meta = ranges
    table = u32(raw, 0)
    metadata_size = meta[1] - meta[0]
    if not 64 <= table <= (64 << 20) or table+metadata_size > len(raw):
        raise ValueError("元数据位置无效或数据不完整")
    entry = u32(raw, table)
    globals_count = u16(raw, table+4) + u16(raw, table+6)
    ref_dialogue, ref_log, ref_meta = FINGERPRINTS[name]
    if (sha256(raw[table+4:table+metadata_size]).hexdigest() != ref_meta
            or not 4 <= entry < table or raw[entry] != 1):
        raise ValueError("版本元数据或脚本入口不匹配")
    at = boundaries(raw, table)
    if not at[entry]:
        raise ValueError("入口未落在指令开头")
    first, click, selected, prefix = FIXED[name]
    try:
        row, layout = detect(raw, at, globals_count)
        d = shape(raw, at, row-prefix, dialogue[1]-dialogue[0])
        log_prefix = first - history[0]
        h = shape(raw, at, layout.hits[0]-log_prefix, history[1]-history[0],
                  (layout.selected, layout.slots, layout.ages), padding(raw, layout.hits))
        if (d, h) != (ref_dialogue, ref_log):
            raise ValueError("对白或历史窗口结构不匹配")
        return layout
    except ValueError:
        # Only a byte-for-byte match of ALL fixed regions may break a tie.
        hits = tuple(first+40*i for i in range(5))
        if (table == meta[0] and all(at[pc] for pc in (*hits, click))
                and all(sha256(raw[lo:hi]).hexdigest() == digest for lo, hi, digest in ranges)):
            return Layout("fixed", globals_count, hits, click, selected, selected+11, selected+8,
                          dialogue[0]+prefix)
        raise
