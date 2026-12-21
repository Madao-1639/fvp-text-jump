# FVP 回跳兼容说明第三版

回跳工具作者可以为普通 HCB 或已加入脚本回跳的 HCB 附带一份小型 JSON。原引擎、Steam 插件和 RFVP 各自校验。三个项目可以独立构建和运行，不需要共享存档、历史数据库或运行时。

## 文件名和生成

将说明放在 HCB 同一目录，完整文件名后追加 `.rfvp-rewind.json`。例如 `scn.hcb.rfvp-rewind.json`。普通玩家无需手动生成。下列命令适用于带第三版支持的 `rewind_map.py` 和 Python 3.10 或更新版本。该工具独立维护，未随 RFVP 或 FVP main 发行包提供。

在包含 `rewind_map.py` 的文件夹打开终端，将示例路径和实现名换成实际值。每行都是可单独执行的命令。

```powershell
python rewind_map.py "普通版/scn.hcb" --plain --implementation my-port --version 1.0
python rewind_map.py "普通版/scn.hcb" "回跳版/scn.hcb" --implementation my-port --version 1.0
```

第一行生成普通版说明，第二行生成回跳版说明。工具只读输入，拒绝覆盖已有说明。第二行要求两个输入来自同一版汉化，差异仅限回跳修改。无法识别区段但已有完整回跳信息时可输出第二版。普通版不猜测未知作品。

## 数据约定

使用 UTF-8 无 BOM，最大 16384 字节。字段名不得重复。结构见 [JSON Schema](rewind-v3.schema.json)。所有 SHA-256 均为 64 位小写十六进制串。文件偏移从零开始，区间包含起点且不包含终点。

| 字段 | 含义 |
| --- | --- |
| `schema`、`kind` | 固定为 `rfvp-rewind/3`。普通脚本用 `plain`，旧脚本回跳用 `hcb` |
| `game` | 作品及发行版本标识，由本地 `rewind-games.json` 依据普通 HCB 的内容识别。Steam 和非 Steam 版本分别登记 |
| `script_version` | `sha256-` 加普通脚本摘要前 16 位，便于显示和比对。完整校验仍使用 `original` |
| `implementation.id`、`implementation.version` | 生成说明的工具或插件名称、版本，与脚本版本分开记录 |
| `hash`、`original`、`size` | 当前文件摘要、普通版完整摘要、普通版字节数。普通版的两个摘要相等 |
| `script_regions` | 沿用 HoshiMemo CN HD Port 的 `file`、`algorithm` 和 `regions` 结构。文件名为标准脚本名，仅用于比对，不作为文件路径打开。算法固定为 `sha256` |
| `plugin` | 仅插件包声明。包含 `interface`、`abi_version`、`arch`、`host_version`。Steam 本篇使用 HoshiPlugin、ABI 1、x86 和 0.2.0-beta.2。RFVP 无需加载此 DLL |

### 区段如何计算

校验者用本地普通脚本，或在内存中还原回跳版的普通视图。先移除插入区、按需恢复文件头的元数据偏移并还原指令，再核对完整摘要。只有普通视图用于计算下表中的三个区段。起止偏移写作 `0x` 加大写十六进制数，无多余前导零，摘要写入 `sha256`。

| `regions` 下的键 | 定位方法 |
| --- | --- |
| `dialogue` | 第一处历史写入指令组的起点减 `dialogue_prefix`，长度为 `dialogue_size` |
| `history` | 第一行命中返回点减 `0x353`，到历史点击返回点加 `0x91`，行距变化时终点独立计算 |
| `metadata` | 文件头提供元数据起点，长度为 `metadata_size`。作品识别可排除入口地址的前四个字节，区段摘要包含这四个字节 |

目录中的 `original` 精确匹配项优先，其余条目按元数据内容匹配。维护新版本时应在三个仓库同步登记并实测。脚本名、短版本号或提供方自述不能代替实际内容校验。

### 回跳接入点

- `plain` 使用零值 `start`、`length` 和空数组 `edits`、`targets`，省略两个回跳区摘要。
- `hcb` 的 `start` 和 `length` 标识当前文件中的追加区，允许文件尾追加和元数据前插入。长度上限为 65536 字节。
- `edits` 记录来源偏移与被覆盖的完整原指令十六进制串，`targets` 记录同一来源偏移与实际跳转目标。两者使用升序、等长、无重复的数对数组，地址用 JSON 整数。支持 9、11、12 或 13 处接入点，每处 5、6 或 8 字节。
- 计算 `native_sha256` 时，每处依次写入来源偏移的四字节小端整数、长度的一字节整数和原指令字节，按顺序拼接后计算一次摘要。`block_sha256` 直接对追加区计算。均不依赖 JSON 的键顺序或空白。

## 消费端行为

- 原引擎七作管理器从实际脚本解析位置。普通版说明只用于核验。检测到匹配的旧脚本回跳时，提示先恢复普通版，禁止叠加。删除 JSON 不会卸载脚本回跳。
- Steam 插件将受 DLL 校验的清单放在 `plugin/FVP-Text-Jump/rewind.json`。启动时还会核对宿主 ABI、EXE 和脚本完整摘要。外部说明无法扩大插件支持范围。
- RFVP 兼容第一、第二和第三版。匹配的普通版说明不创建回跳映射。声明为普通版也会照常检查第三方回跳。说明失效时继续动态解析和已知版本校验。无法安全接管的可疑脚本会提示 E207。
- 附加说明只描述现有内容。摘要用于发现不一致，不能证明文件来自何人。任何一方均不得依据说明单独提供的地址执行代码。
