# 文本回跳原理与 HCB 字节码

## 工作原理

补丁修改游戏的 HCB 字节码，把回跳逻辑接入 FVP 原有的对话、历史记录与存读档流程。管理器负责在本地校验、备份和替换 HCB。安装后，游戏通过原有的汉化入口启动，由引擎执行补丁逻辑。

对话生成快照时，补丁将历史行与回跳存档关联。1.05 使用编号 600 至 663 的 64 个专用槽，写满后循环覆盖。点击历史台词时，脚本会定位对应的存档，验证它仍有效，再调用原生读档恢复当时的游戏状态；点在行首的角色头像或扩音器图标上则重播该行语音。

不同版本的对话和历史记录函数有各自的挂接位置与历史行编号。[樱花萌放构建代码](../build_sakura.py) · [HD 和 FHD 构建代码](../build_hd.py) · [图标触发派生](../trigger.py)

## 点击触发：图标走语音，行内其他位置回跳

1.06 以前的版本按光标位置分流：历史画面中线左侧重播语音，右侧回跳。画面宽度随游戏变化，同一位置在不同作品里含义不同。现在改成按点击对象分流，玩家看到图标就知道那是语音入口。

分流由两段字节码完成，原逻辑与回跳校验链都不动。

**`activate` 前导**：原版是 `syscall InputGetCursX ; push_return ; push_i16 <中线> ; le ; jz <语音>`，13 字节。替换成 `push_global <flag> ; jz <回跳>` 加一条跳到语音分支的 `jmp`，同为 13 字节，所以它后面的代码一律不移动。

**每帧检测块**：追加在注入代码末尾。历史画面每帧跑一次，逐行逐图标调 `PrimHit`，命中就把行号写进行槽位码并置 flag，然后照原样 `call` 原生行处理函数。它接管的是原生行处理的入口指令，栈上已经有那个 `push_true` 实参，所以进出一致、不改栈帧。

```text
每帧（历史画面）
    左键未按下 → 直接进原生行处理
    逐行 × 逐图标：PrimHit(图标基号 + 行表[行], true)
        命中 → 行槽位码 = 行 + 1；flag = true；跳出循环
    call 原生行处理 → 继续原生流程
点击分派
    flag 为真 → 原生语音分支
    flag 为空 → 回跳校验链
```

这些地址全部由脚本本身反推，不写死，见 [图标触发派生](../trigger.py)：

| 需要的东西 | 从哪里取 |
| --- | --- |
| 行数 | `activate` 所在函数里的 `g ROW ; i8 1 ; le ; g ROW ; i8 N ; ge` 上界 |
| 行表 | 同一函数里的 `g ROW ; i8 1 ; sub ; push_global_table T` |
| 图标基号 | 同一函数里被 `A + T[row]` 寻址的 `push_i16 A`，每个图标一列 |
| 检测位点 | 历史帧函数里、行命中链调用之后紧跟 `push_true ; call` 的那条 `call` |
| 行槽位码变量 | 行命中链唯一的 `pop_global` |
| flag 槽 | 持久区划分之下第一个未被引用的全局 |

反推失败即中止构建，不会退化成「改错位置但能装」。清单里可以给单作写 `icon_trigger=False`，该作继续用原来的中线分流。

派生逻辑覆盖 `build_hd.py` 的八款作品。《樱花萌放》走独立的 [构建代码](../build_sakura.py)，仍是中线分流。

`profiles.json` 里的预置差分仍是中线分流版。装上它们得到的还是旧触发；要用新触发，得在持有原始脚本的机器上重跑 `python build.py`，让每份差分按上面的派生重新生成。重建前可以先跑 `python trigger.py <脚本> --close-history <偏移> --activate <偏移>`，确认这份脚本的布局能被反推出来。

## 1.06 白永 FHD 与 Finale FHD 内置版

离民移植补全版的 `*.chb` 文件仍使用 FVP HCB 字节码。`package_release.py` 校验两份汉化原包与对应中文脚本的 SHA-256，再用 `build_hd.py` 的 FHD 模板合并回跳逻辑。构建时在原代码末端各插入 994 字节，重定向对话、存档及历史记录分支，并更新文件开头的代码段边界。边界后的元数据按原字节保留。两作继续循环使用 600 至 663 号存档槽。[打包入口](../package_release.py) · [FHD 构建代码](../build_hd.py)

| 中文脚本 | 代码段末端（原版 → 1.06） | 对话入口跳转的原始字节 | 历史行点击跳转的原始字节 |
| --- | --- | --- | --- |
| `WhiteEternity-CN.chb` | `0x4FC25D` → `0x4FC63F` | `0x05C2C2` 为 `06 5D C2 4F 00` | `0x09F9F2` 为 `06 42 C4 4F 00` |
| `AstralAir_FHD_Finale-CN.chb` | `0x23436C` → `0x23474E` | `0x072778` 为 `06 6C 43 23 00` | `0x0BDBE9` 为 `06 51 45 23 00` |

表中 `06` 是无条件跳转，后四字节是小端目标地址。例如本篇 `0x09F9F2` 跳到 `0x4FC442`。回跳新增逻辑可读成下列控制流。

```text
新台词进入等待 → 分配下一个循环槽 → 调用游戏快照路径
历史行写入 → 关联当前快照及槽的代次
点击历史行（非图标处）→ 核对槽仍属于该历史行 → 请求关闭历史窗口
历史窗口退出 → 调用原生 Load(slot) → 恢复对应台词状态
```

安装时用日文 HCB 的全局变量区大小及对话、等待、历史点击与退出函数的结构识别底版。立绘从游戏目录的 `graph_bs.bin` 读取，使用与汉化脚本一致的文件名解码，并校验脚本引用的角色资源。管理器生成 `FVPLOG.ini`，记录当前目录内中文程序的 UTF-16LE 绝对路径和字体选项。启动前检查 CHB、三个启动文件的哈希及缓存目标。卸载根据 `.fvp-jump-direct` 的事务记录恢复安装前的文件，包括旧的 `FVPLOG.ini`，并保留普通存档。[安装与恢复](../direct.py) · [立绘和启动配置](../astral.py) · [FVPLoader 配置及启动实现](https://github.com/xmoezzz/FVPLoader/blob/master/source/FVPLoaderGui/FVPLoaderGui.cpp)

七作 ZIP 里的三段 WMV 视频共 525,407,526 字节，新增界面图像的压缩数据共 43,366,544 字节。游戏本体和原版立绘仍由玩家的游戏目录提供。

## 对照样本

基线是 1.05 发布包支持的《樱花萌放》汉化版所用的 Sakura.hcb，尚未安装回跳补丁。对照版本由 1.05 发布包中的字节码差分在内存中重建，并与构建代码生成的结果逐字节比较。以下地址均是 HCB 文件的十六进制偏移。

| 校验项 | 值 |
| --- | --- |
| 原 HCB SHA-256 | 946877dd0ed8fbf318ba5c73d20afd46b9dcdc200aa7e8edc610c437cc1c789b |
| 补丁 HCB SHA-256 | 17d259089d3f4a9588bb361a401875d5b89a5aefcdb4a8f63e0d2e8506962d9c |
| 代码段末端及元数据起点（原版 → 1.05） | 0x4C4E4E → 0x4C51C9 |
| 新增字节码长度 | 891 字节 |

补丁修改原代码段的少量指令，将处理逻辑加在代码段末尾，并更新文件头中指向元数据的偏移。元数据内容逐字节一致。反汇编使用 rfvp 的指令格式，并从这份 HCB 读取系统调用名称和参数个数。新增块的标签来自补丁构建代码，原块的少量标签为说明用途。[FVP 操作码](https://github.com/xmoezzz/rfvp/blob/main/crates/rfvp/src/script/opcode.rs) · [系统调用表解析](https://github.com/xmoezzz/rfvp/blob/main/crates/hcb2lua_decompiler/src/parser.rs)

## 控制流 IR

原对话等待流程在 0x04DA3E 已经会调用 0x037A97，后者含有 SaveCreate(3, nil) 和 ThreadNext()。补丁在这条原生快照路径上增加分配回跳槽、记录历史行和写盘的步骤。原历史列表的点击处理从 0x08B088 开始，补丁修改其中 0x08B231 的点击分支。原历史窗口在点击处理返回 9999 时本来就会走退出路径，补丁利用这个返回值在退出处理的后段调用 Load(slot)。

下面是从字节码归纳的伪代码。它省略了等输入和快进恢复的部分分支，精确指令见后文。

```text
对话路径
    原生 HistorySet(2, voice) 的包装逻辑给当前历史行标记待捕获
    进入原生快照路径时，把该行关联到回跳存档序号 generation
    原生快照生成后，如果存在待写的 generation
        slot = 600 + (generation % 64)
        SaveWrite(slot)
        ThreadNext()
        标记该槽已写入，清除待写状态

历史行点击
    若逻辑光标 x < 640，恢复原语音分支
    从选中行取历史行龄，查找 generation
    检查行龄、generation 是否在最近 64 个槽的范围内、槽的写入标记
    slot = 600 + (generation % 64)
    检查 SaveData(1, slot, nil) 表示槽存在
    检查 HistoryGet(1, 行龄) 与 SaveData(6, slot, nil) 的预览文本一致
    记下 pending_load_slot = slot
    返回 9999，让原历史窗口开始退出
    任一检查失败则走不可用反馈

历史窗口的退出路径（原清理代码之后）
    如果 pending_load_slot 在 600 至 663 之间
        slot = pending_load_slot
        pending_load_slot = nil
        Load(slot)
        ThreadNext()
    跳到原退出位置 0x08AC46
```

## 原文件的全部改动位置

表中的原字节和替换字节均从实际对照文件读取。0x04DA57 与 0x04DA5C 是同一次重定向的两段编辑，它们合在一起覆盖原来的三条指令。

| 偏移 | 原字节 | 1.05 字节 | 用途 |
| --- | --- | --- | --- |
| 0x000000 | 4e 4e 4c 00 | c9 51 4c 00 | 更新元数据的起始偏移 |
| 0x037A9A | 0b f6 00 0c 00 | 06 e0 4e 4c 00 | 快照前分配槽并记录历史行 |
| 0x037ABC | 07 c6 7a 03 00 | 06 58 4f 4c 00 | 快照后进入回跳写出或恢复分支 |
| 0x04CF38 | 0f ed 00 16 00 | 06 4e 4e 4c 00 | 初始化本次对话的临时状态 |
| 0x04D06D | 0c 02 0f 25 01 | 06 cc 4e 4c 00 | 包装历史行写入 |
| 0x04D1FE | 0c 02 0f 25 01 | 06 d6 4e 4c 00 | 包装另一条历史行写入路径 |
| 0x04D5A4 | 08 08 03 1a 00 | 06 64 4e 4c 00 | 标记历史进入下一行 |
| 0x04D7CC | 06 d4 d7 04 00 | 06 2a 4f 4c 00 | 快进时进入同一快照路径 |
| 0x04DA57 | 08 16 12 06 64 | 06 af 4f 4c 00 | 快照返回后的等待、快进与恢复处理 |
| 0x04DA5C | da 04 00 | 04 04 04 | 填充被上条重定向覆盖后的三个字节 |
| 0x04DE7D | 02 8c de 04 00 | 06 3c 4f 4c 00 | 离开对话等待前的补捕获分支 |
| 0x08ABF4 | 06 46 ac 08 00 | 06 c5 50 4c 00 | 历史窗口退出处检查并执行待处理的读档 |
| 0x08B231 | 0f 24 05 0c 01 | 06 16 50 4c 00 | 历史行的点击处理和回跳槽校验 |

## 原生代码和重定向对照

每行给出文件偏移、实际字节和指令。两份文件中的关键片段都从指令边界开始。

### 对话等待流程中的原生快照调用 · 补丁前

```text
04DA3E  02 97 7a 03 00           call 0x037A97
04DA43  03 85 00                 syscall #133 ThreadNext (0 args)
04DA46  14                       push_return
04DA47  16 13                    pop_stack 19
04DA49  10 13                    push_stack 19
04DA4B  09                       push_true
04DA4C  22                       set_e
04DA4D  07 57 da 04 00           jz 0x04DA57
04DA52  02 6a 7b 03 00           call 0x037B6A
04DA57  08                       push_nil
04DA58  16 12                    pop_stack 18
04DA5A  06 64 da 04 00           jmp 0x04DA64
```

### 对话等待流程中的原生快照调用 · 1.05

```text
04DA3E  02 97 7a 03 00           call 0x037A97
04DA43  03 85 00                 syscall #133 ThreadNext (0 args)
04DA46  14                       push_return
04DA47  16 13                    pop_stack 19
04DA49  10 13                    push_stack 19
04DA4B  09                       push_true
04DA4C  22                       set_e
04DA4D  07 57 da 04 00           jz 0x04DA57
04DA52  02 6a 7b 03 00           call 0x037B6A
04DA57  06 af 4f 4c 00           jmp 0x4C4FAF <after_input_checkpoint>
04DA5C  04                       ret
04DA5D  04                       ret
04DA5E  04                       ret
```

### 原生快照子程序 · 补丁前

```text
037A97  01 00 01                 init_stack 0 1
037A9A  0b f6 00                 push_i16 246
037A9D  0c 00                    push_i8 0
037A9F  02 7c 76 03 00           call 0x03767C
037AA4  02 7c 7a 03 00           call 0x037A7C
037AA9  0c 03                    push_i8 3
037AAB  08                       push_nil
037AAC  03 5d 00                 syscall #93 SaveCreate (2 args)
037AAF  14                       push_return
037AB0  16 00                    pop_stack 0
037AB2  03 85 00                 syscall #133 ThreadNext (0 args)
037AB5  14                       push_return
037AB6  16 00                    pop_stack 0
037AB8  10 00                    push_stack 0
037ABA  09                       push_true
037ABB  22                       set_e
037ABC  07 c6 7a 03 00           jz 0x037AC6 <original_snapshot_tail>
037AC1  02 6a 7b 03 00           call 0x037B6A
037AC6  04                       ret
037AC7  04                       ret
```

### 原生快照子程序 · 1.05

```text
037A97  01 00 01                 init_stack 0 1
037A9A  06 e0 4e 4c 00           jmp 0x4C4EE0 <prepare>
037A9F  02 7c 76 03 00           call 0x03767C
037AA4  02 7c 7a 03 00           call 0x037A7C
037AA9  0c 03                    push_i8 3
037AAB  08                       push_nil
037AAC  03 5d 00                 syscall #93 SaveCreate (2 args)
037AAF  14                       push_return
037AB0  16 00                    pop_stack 0
037AB2  03 85 00                 syscall #133 ThreadNext (0 args)
037AB5  14                       push_return
037AB6  16 00                    pop_stack 0
037AB8  10 00                    push_stack 0
037ABA  09                       push_true
037ABB  22                       set_e
037ABC  06 58 4f 4c 00           jmp 0x4C4F58 <after_snapshot>
037AC1  02 6a 7b 03 00           call 0x037B6A
037AC6  04                       ret
037AC7  04                       ret
```

### 历史行写入 · 补丁前

```text
04D06D  0c 02                    push_i8 2
04D06F  0f 25 01                 push_global 293
04D072  03 1a 00                 syscall #26 HistorySet (2 args)
```

### 历史行写入 · 1.05

```text
04D06D  06 cc 4e 4c 00           jmp 0x4C4ECC <history_row_from_04D06D>
04D072  03 1a 00                 syscall #26 HistorySet (2 args)
```

### 历史列表中的行点击分支 · 补丁前

```text
08B231  0f 24 05                 push_global 1316
08B234  0c 01                    push_i8 1
08B236  1b                       sub
08B237  11 2f 05                 push_global_table 1327
08B23A  11 2d 05                 push_global_table 1325
08B23D  16 00                    pop_stack 0
08B23F  10 00                    push_stack 0
08B241  0f 24 05                 push_global 1316
08B244  0c 01                    push_i8 1
08B246  1b                       sub
08B247  11 2f 05                 push_global_table 1327
08B24A  11 2e 05                 push_global_table 1326
08B24D  02 8c b4 08 00           call 0x08B48C
```

### 历史列表中的行点击分支 · 1.05

```text
08B231  06 16 50 4c 00           jmp 0x4C5016 <activate>
08B236  1b                       sub
08B237  11 2f 05                 push_global_table 1327
08B23A  11 2d 05                 push_global_table 1325
08B23D  16 00                    pop_stack 0
08B23F  10 00                    push_stack 0
08B241  0f 24 05                 push_global 1316
08B244  0c 01                    push_i8 1
08B246  1b                       sub
08B247  11 2f 05                 push_global_table 1327
08B24A  11 2e 05                 push_global_table 1326
08B24D  02 8c b4 08 00           call 0x08B48C
```

### 历史窗口退出分支（含原有 9999 检查） · 补丁前

```text
08ABD5  03 1f 00                 syscall #31 InputGetDown (0 args)
08ABD8  14                       push_return
08ABD9  0c 03                    push_i8 3
08ABDB  1f                       bit_test
08ABDC  10 00                    push_stack 0
08ABDE  0b 0f 27                 push_i16 9999
08ABE1  22                       set_e
08ABE2  21                       or
08ABE3  07 fe ab 08 00           jz 0x08ABFE
08ABE8  02 4c a9 08 00           call 0x08A94C
08ABED  0f da 00                 push_global 218
08ABF0  08                       push_nil
08ABF1  03 04 00                 syscall #4 AudioStop (2 args)
08ABF4  06 46 ac 08 00           jmp 0x08AC46 <original_history_exit>
```

### 历史窗口退出分支（含原有 9999 检查） · 1.05

```text
08ABD5  03 1f 00                 syscall #31 InputGetDown (0 args)
08ABD8  14                       push_return
08ABD9  0c 03                    push_i8 3
08ABDB  1f                       bit_test
08ABDC  10 00                    push_stack 0
08ABDE  0b 0f 27                 push_i16 9999
08ABE1  22                       set_e
08ABE2  21                       or
08ABE3  07 fe ab 08 00           jz 0x08ABFE
08ABE8  02 4c a9 08 00           call 0x08A94C
08ABED  0f da 00                 push_global 218
08ABF0  08                       push_nil
08ABF1  03 04 00                 syscall #4 AudioStop (2 args)
08ABF4  06 c5 50 4c 00           jmp 0x4C50C5 <close_history>
```

## 1.05 新增字节码全段反汇编

包括对话捕获、历史行点击校验、退出时读档，以及检查槽是否已写入的辅助函数。

### 新增代码

```text
start:
4C4E4E  08                       push_nil
4C4E4F  15 28 07                 pop_global 1832
4C4E52  08                       push_nil
4C4E53  15 29 07                 pop_global 1833
4C4E56  08                       push_nil
4C4E57  15 f0 06                 pop_global 1776
4C4E5A  0f ed 00                 push_global 237
4C4E5D  16 00                    pop_stack 0
4C4E5F  06 3d cf 04 00           jmp 0x04CF3D
advance:
4C4E64  08                       push_nil
4C4E65  08                       push_nil
4C4E66  03 1a 00                 syscall #26 HistorySet (2 args)
4C4E69  09                       push_true
4C4E6A  15 25 07                 pop_global 1829
4C4E6D  06 a9 d5 04 00           jmp 0x04D5A9
row:
4C4E72  01 00 00                 init_stack 0 0
4C4E75  0c 40                    push_i8 64
4C4E77  11 12 07                 push_global_table 1810
4C4E7A  07 84 4e 4c 00           jz 0x4C4E84
4C4E7F  06 8b 4e 4c 00           jmp 0x4C4E8B
4C4E84  0c 40                    push_i8 64
4C4E86  0c 01                    push_i8 1
4C4E88  17 12 07                 pop_global_table 1810
4C4E8B  0f 26 07                 push_global 1830
4C4E8E  08                       push_nil
4C4E8F  22                       set_e
4C4E90  0f 25 07                 push_global 1829
4C4E93  21                       or
4C4E94  07 b5 4e 4c 00           jz 0x4C4EB5 <same_row>
4C4E99  0f 26 07                 push_global 1830
4C4E9C  08                       push_nil
4C4E9D  22                       set_e
4C4E9E  07 a8 4e 4c 00           jz 0x4C4EA8
4C4EA3  0c 00                    push_i8 0
4C4EA5  15 26 07                 pop_global 1830
4C4EA8  0f 26 07                 push_global 1830
4C4EAB  0c 01                    push_i8 1
4C4EAD  1a                       add
4C4EAE  15 26 07                 pop_global 1830
4C4EB1  08                       push_nil
4C4EB2  15 25 07                 pop_global 1829
same_row:
4C4EB5  0f 26 07                 push_global 1830
4C4EB8  0c 40                    push_i8 64
4C4EBA  1e                       mod
4C4EBB  08                       push_nil
4C4EBC  17 12 07                 pop_global_table 1810
4C4EBF  09                       push_true
4C4EC0  15 29 07                 pop_global 1833
4C4EC3  0c 02                    push_i8 2
4C4EC5  0f 25 01                 push_global 293
4C4EC8  03 1a 00                 syscall #26 HistorySet (2 args)
4C4ECB  04                       ret
history_row_from_04D06D:
4C4ECC  02 72 4e 4c 00           call 0x4C4E72 <row>
4C4ED1  06 75 d0 04 00           jmp 0x04D075
history_row_from_04D1FE:
4C4ED6  02 72 4e 4c 00           call 0x4C4E72 <row>
4C4EDB  06 06 d2 04 00           jmp 0x04D206
prepare:
4C4EE0  0f 29 07                 push_global 1833
4C4EE3  07 20 4f 4c 00           jz 0x4C4F20 <native_prepare>
4C4EE8  08                       push_nil
4C4EE9  15 29 07                 pop_global 1833
4C4EEC  0f ca 0d                 push_global 3530
4C4EEF  08                       push_nil
4C4EF0  22                       set_e
4C4EF1  07 fb 4e 4c 00           jz 0x4C4EFB
4C4EF6  0c 00                    push_i8 0
4C4EF8  15 ca 0d                 pop_global 3530
4C4EFB  0f ca 0d                 push_global 3530
4C4EFE  0c 01                    push_i8 1
4C4F00  1a                       add
4C4F01  15 ca 0d                 pop_global 3530
4C4F04  0f ca 0d                 push_global 3530
4C4F07  0c 00                    push_i8 0
4C4F09  02 07 51 4c 00           call 0x4C5107 <mark>
4C4F0E  0f ca 0d                 push_global 3530
4C4F11  15 28 07                 pop_global 1832
4C4F14  0f 26 07                 push_global 1830
4C4F17  0c 40                    push_i8 64
4C4F19  1e                       mod
4C4F1A  0f ca 0d                 push_global 3530
4C4F1D  17 12 07                 pop_global_table 1810
native_prepare:
4C4F20  0b f6 00                 push_i16 246
4C4F23  0c 00                    push_i8 0
4C4F25  06 9f 7a 03 00           jmp 0x037A9F
held_input:
4C4F2A  0f 29 07                 push_global 1833
4C4F2D  07 d4 d7 04 00           jz 0x04D7D4
4C4F32  0c 03                    push_i8 3
4C4F34  15 ef 06                 pop_global 1775
4C4F37  06 3e da 04 00           jmp 0x04DA3E
before_cleanup:
4C4F3C  0f 29 07                 push_global 1833
4C4F3F  07 4e 4f 4c 00           jz 0x4C4F4E <native_cleanup>
4C4F44  0c 01                    push_i8 1
4C4F46  15 ef 06                 pop_global 1775
4C4F49  06 3e da 04 00           jmp 0x04DA3E
native_cleanup:
4C4F4E  02 8c de 04 00           call 0x04DE8C
4C4F53  06 82 de 04 00           jmp 0x04DE82
after_snapshot:
4C4F58  07 84 4f 4c 00           jz 0x4C4F84 <capture>
4C4F5D  0f ef 06                 push_global 1775
4C4F60  07 c1 7a 03 00           jz 0x037AC1
4C4F65  0f ef 06                 push_global 1775
4C4F68  0c 03                    push_i8 3
4C4F6A  22                       set_e
4C4F6B  07 7a 4f 4c 00           jz 0x4C4F7A <restore_at_exit>
4C4F70  0c 04                    push_i8 4
4C4F72  15 ef 06                 pop_global 1775
4C4F75  06 c1 7a 03 00           jmp 0x037AC1
restore_at_exit:
4C4F7A  0c 02                    push_i8 2
4C4F7C  15 ef 06                 pop_global 1775
4C4F7F  06 c1 7a 03 00           jmp 0x037AC1
capture:
4C4F84  0f 28 07                 push_global 1832
4C4F87  07 c6 7a 03 00           jz 0x037AC6 <original_snapshot_tail>
4C4F8C  0f 28 07                 push_global 1832
4C4F8F  0c 40                    push_i8 64
4C4F91  1e                       mod
4C4F92  0b 58 02                 push_i16 600
4C4F95  1a                       add
4C4F96  03 60 00                 syscall #96 SaveWrite (1 args)
4C4F99  03 85 00                 syscall #133 ThreadNext (0 args)
4C4F9C  0f 28 07                 push_global 1832
4C4F9F  0c 01                    push_i8 1
4C4FA1  02 07 51 4c 00           call 0x4C5107 <mark>
4C4FA6  08                       push_nil
4C4FA7  15 28 07                 pop_global 1832
4C4FAA  06 c6 7a 03 00           jmp 0x037AC6 <original_snapshot_tail>
after_input_checkpoint:
4C4FAF  0f ef 06                 push_global 1775
4C4FB2  07 0e 50 4c 00           jz 0x4C500E <native_wait>
4C4FB7  0f ef 06                 push_global 1775
4C4FBA  0c 03                    push_i8 3
4C4FBC  22                       set_e
4C4FBD  07 cb 4f 4c 00           jz 0x4C4FCB <after_early_capture>
4C4FC2  08                       push_nil
4C4FC3  15 ef 06                 pop_global 1775
4C4FC6  06 d4 d7 04 00           jmp 0x04D7D4
after_early_capture:
4C4FCB  0f ef 06                 push_global 1775
4C4FCE  0c 01                    push_i8 1
4C4FD0  22                       set_e
4C4FD1  07 df 4f 4c 00           jz 0x4C4FDF <after_restore>
4C4FD6  08                       push_nil
4C4FD7  15 ef 06                 pop_global 1775
4C4FDA  06 4e 4f 4c 00           jmp 0x4C4F4E <native_cleanup>
after_restore:
4C4FDF  0f ef 06                 push_global 1775
4C4FE2  0c 04                    push_i8 4
4C4FE4  22                       set_e
4C4FE5  08                       push_nil
4C4FE6  15 ef 06                 pop_global 1775
4C4FE9  08                       push_nil
4C4FEA  15 28 07                 pop_global 1832
4C4FED  08                       push_nil
4C4FEE  15 7e 00                 pop_global 126
4C4FF1  08                       push_nil
4C4FF2  15 7b 00                 pop_global 123
4C4FF5  08                       push_nil
4C4FF6  15 ac 07                 pop_global 1964
4C4FF9  08                       push_nil
4C4FFA  16 11                    pop_stack 17
4C4FFC  03 09 00                 syscall #9 ControlPulse (0 args)
4C4FFF  07 09 50 4c 00           jz 0x4C5009 <restore_wait>
4C5004  06 d4 d7 04 00           jmp 0x04D7D4
restore_wait:
4C5009  06 a8 d8 04 00           jmp 0x04D8A8
native_wait:
4C500E  08                       push_nil
4C500F  16 12                    pop_stack 18
4C5011  06 64 da 04 00           jmp 0x04DA64
activate:
4C5016  03 1d 00                 syscall #29 InputGetCursX (0 args)
4C5019  14                       push_return
4C501A  0b 80 02                 push_i16 640
4C501D  25                       set_ge
4C501E  07 fd 50 4c 00           jz 0x4C50FD <voice>
4C5023  0f 24 05                 push_global 1316
4C5026  0c 01                    push_i8 1
4C5028  1b                       sub
4C5029  11 2f 05                 push_global_table 1327
4C502C  11 2c 05                 push_global_table 1324
4C502F  16 00                    pop_stack 0
4C5031  10 00                    push_stack 0
4C5033  16 01                    pop_stack 1
4C5035  10 01                    push_stack 1
4C5037  0c 40                    push_i8 64
4C5039  26                       set_l
4C503A  07 ef 50 4c 00           jz 0x4C50EF <unavailable>
4C503F  0f 26 07                 push_global 1830
4C5042  10 01                    push_stack 1
4C5044  24                       set_g
4C5045  07 ef 50 4c 00           jz 0x4C50EF <unavailable>
4C504A  0f 26 07                 push_global 1830
4C504D  10 01                    push_stack 1
4C504F  1b                       sub
4C5050  0c 40                    push_i8 64
4C5052  1e                       mod
4C5053  11 12 07                 push_global_table 1810
4C5056  16 02                    pop_stack 2
4C5058  10 02                    push_stack 2
4C505A  07 ef 50 4c 00           jz 0x4C50EF <unavailable>
4C505F  0f ca 0d                 push_global 3530
4C5062  10 02                    push_stack 2
4C5064  1b                       sub
4C5065  16 01                    pop_stack 1
4C5067  10 01                    push_stack 1
4C5069  0c 00                    push_i8 0
4C506B  25                       set_ge
4C506C  07 ef 50 4c 00           jz 0x4C50EF <unavailable>
4C5071  10 01                    push_stack 1
4C5073  0c 40                    push_i8 64
4C5075  26                       set_l
4C5076  07 ef 50 4c 00           jz 0x4C50EF <unavailable>
4C507B  10 02                    push_stack 2
4C507D  08                       push_nil
4C507E  02 07 51 4c 00           call 0x4C5107 <mark>
4C5083  14                       push_return
4C5084  0c 01                    push_i8 1
4C5086  22                       set_e
4C5087  07 ef 50 4c 00           jz 0x4C50EF <unavailable>
4C508C  10 02                    push_stack 2
4C508E  0c 40                    push_i8 64
4C5090  1e                       mod
4C5091  0b 58 02                 push_i16 600
4C5094  1a                       add
4C5095  16 02                    pop_stack 2
4C5097  0c 01                    push_i8 1
4C5099  10 02                    push_stack 2
4C509B  08                       push_nil
4C509C  03 5f 00                 syscall #95 SaveData (3 args)
4C509F  14                       push_return
4C50A0  07 ef 50 4c 00           jz 0x4C50EF <unavailable>
4C50A5  0c 01                    push_i8 1
4C50A7  10 00                    push_stack 0
4C50A9  03 19 00                 syscall #25 HistoryGet (2 args)
4C50AC  14                       push_return
4C50AD  0c 06                    push_i8 6
4C50AF  10 02                    push_stack 2
4C50B1  08                       push_nil
4C50B2  03 5f 00                 syscall #95 SaveData (3 args)
4C50B5  14                       push_return
4C50B6  22                       set_e
4C50B7  07 ef 50 4c 00           jz 0x4C50EF <unavailable>
4C50BC  10 02                    push_stack 2
4C50BE  15 f0 06                 pop_global 1776
4C50C1  0b 0f 27                 push_i16 9999
4C50C4  05                       retv
close_history:
4C50C5  0f f0 06                 push_global 1776
4C50C8  0b 58 02                 push_i16 600
4C50CB  25                       set_ge
4C50CC  07 46 ac 08 00           jz 0x08AC46 <original_history_exit>
4C50D1  0f f0 06                 push_global 1776
4C50D4  0b 97 02                 push_i16 663
4C50D7  27                       set_le
4C50D8  07 46 ac 08 00           jz 0x08AC46 <original_history_exit>
4C50DD  0f f0 06                 push_global 1776
4C50E0  08                       push_nil
4C50E1  15 f0 06                 pop_global 1776
4C50E4  03 28 00                 syscall #40 Load (1 args)
4C50E7  03 85 00                 syscall #133 ThreadNext (0 args)
4C50EA  06 46 ac 08 00           jmp 0x08AC46 <original_history_exit>
unavailable:
4C50EF  0c 05                    push_i8 5
4C50F1  08                       push_nil
4C50F2  08                       push_nil
4C50F3  02 12 47 05 00           call 0x054712
4C50F8  06 52 b2 08 00           jmp 0x08B252 <original_activation_tail>
voice:
4C50FD  0f 24 05                 push_global 1316
4C5100  0c 01                    push_i8 1
4C5102  06 36 b2 08 00           jmp 0x08B236 <original_voice_path>
mark:
4C5107  01 02 05                 init_stack 2 5
4C510A  10 fd                    push_stack -3
4C510C  0c 40                    push_i8 64
4C510E  1e                       mod
4C510F  16 00                    pop_stack 0
4C5111  10 00                    push_stack 0
4C5113  0c 18                    push_i8 24
4C5115  26                       set_l
4C5116  07 23 51 4c 00           jz 0x4C5123
4C511B  0f 32 08                 push_global 2098
4C511E  06 38 51 4c 00           jmp 0x4C5138 <bank>
4C5123  10 00                    push_stack 0
4C5125  0c 30                    push_i8 48
4C5127  26                       set_l
4C5128  07 35 51 4c 00           jz 0x4C5135
4C512D  0f 33 08                 push_global 2099
4C5130  06 38 51 4c 00           jmp 0x4C5138 <bank>
4C5135  0f 35 08                 push_global 2101
bank:
4C5138  16 01                    pop_stack 1
4C513A  10 01                    push_stack 1
4C513C  08                       push_nil
4C513D  22                       set_e
4C513E  07 47 51 4c 00           jz 0x4C5147 <weight>
4C5143  0c 00                    push_i8 0
4C5145  16 01                    pop_stack 1
weight:
4C5147  0c 01                    push_i8 1
4C5149  16 02                    pop_stack 2
4C514B  10 00                    push_stack 0
4C514D  0c 18                    push_i8 24
4C514F  1e                       mod
4C5150  16 03                    pop_stack 3
weight_loop:
4C5152  10 03                    push_stack 3
4C5154  0c 00                    push_i8 0
4C5156  24                       set_g
4C5157  07 6f 51 4c 00           jz 0x4C516F <bit>
4C515C  10 02                    push_stack 2
4C515E  0c 02                    push_i8 2
4C5160  1c                       mul
4C5161  16 02                    pop_stack 2
4C5163  10 03                    push_stack 3
4C5165  0c 01                    push_i8 1
4C5167  1b                       sub
4C5168  16 03                    pop_stack 3
4C516A  06 52 51 4c 00           jmp 0x4C5152 <weight_loop>
bit:
4C516F  10 01                    push_stack 1
4C5171  10 02                    push_stack 2
4C5173  0c 02                    push_i8 2
4C5175  1c                       mul
4C5176  1e                       mod
4C5177  10 02                    push_stack 2
4C5179  25                       set_ge
4C517A  07 86 51 4c 00           jz 0x4C5186 <bit_clear>
4C517F  0c 01                    push_i8 1
4C5181  06 88 51 4c 00           jmp 0x4C5188 <bit_value>
bit_clear:
4C5186  0c 00                    push_i8 0
bit_value:
4C5188  16 04                    pop_stack 4
4C518A  10 fe                    push_stack -2
4C518C  08                       push_nil
4C518D  22                       set_e
4C518E  07 96 51 4c 00           jz 0x4C5196 <update_bit>
4C5193  10 04                    push_stack 4
4C5195  05                       retv
update_bit:
4C5196  10 01                    push_stack 1
4C5198  10 fe                    push_stack -2
4C519A  10 04                    push_stack 4
4C519C  1b                       sub
4C519D  10 02                    push_stack 2
4C519F  1c                       mul
4C51A0  1a                       add
4C51A1  16 01                    pop_stack 1
4C51A3  10 00                    push_stack 0
4C51A5  0c 18                    push_i8 24
4C51A7  26                       set_l
4C51A8  07 b3 51 4c 00           jz 0x4C51B3
4C51AD  10 01                    push_stack 1
4C51AF  15 32 08                 pop_global 2098
4C51B2  04                       ret
4C51B3  10 00                    push_stack 0
4C51B5  0c 30                    push_i8 48
4C51B7  26                       set_l
4C51B8  07 c3 51 4c 00           jz 0x4C51C3
4C51BD  10 01                    push_stack 1
4C51BF  15 33 08                 pop_global 2099
4C51C2  04                       ret
4C51C3  10 01                    push_stack 1
4C51C5  15 35 08                 pop_global 2101
4C51C8  04                       ret
```

## 用现成的工具查看

rfvp 的 `disassembler` 会输出带地址和操作数的 YAML，`hcb2lua_decompiler` 可以生成 Lua 形式的反编译结果。本文的字节对照使用本地解码。[rfvp 反汇编器](https://github.com/xmoezzz/rfvp/tree/main/crates/disassembler) · [rfvp Lua 反编译器](https://github.com/xmoezzz/rfvp/tree/main/crates/hcb2lua_decompiler)

在 rfvp 源码仓库根目录运行以下命令。

```powershell
cargo run -p disassembler -- --input "before.hcb" --output "before-disasm"
cargo run -p disassembler -- --input "after.hcb" --output "after-disasm"
cargo run -p hcb2lua_decompiler -- --input "after.hcb" --output "after.lua"
```

上面的 `before.hcb` 和 `after.hcb` 是两份待分析副本的示例文件名。如需切换文本编码，按实际 HCB 在命令末尾加 `--lang gbk` 或 `--lang utf8`，默认是 `sjis`。核对补丁控制流时，可以直接在 YAML 里按偏移定位各段，或对照上面的原始字节。
