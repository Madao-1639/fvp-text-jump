# 引擎层回跳实现

## 七作独立宿主预览

[使用说明](../engine-rewind/plugin-host/README.md) · [第三方插件接口](../engine-rewind/plugin-host/SDK.md) · [构建脚本](../engine-rewind/plugin-host/build.py)

七作已验证的原引擎导入表相同，构建时核对七份导出定义并生成一份 x86 宿主。仅首次安装沿用引擎导入表适配。原汉化启动器和原启动脚本不改写。单文件版、宿主版和 Steam 的插件包各自独立，不能混装。

- [管理器](../engine-rewind/plugin-host/host_manager.py)备份并校验引擎，按显式安装记录核对插件 ABI、作品范围、入口和文件摘要。更新插件时保留开关，登记失败恢复旧文件。运行期不扫描散落的 DLL。
- [宿主](../engine-rewind/plugin-host/host.c)在原引擎 CRT 进入 WinMain 前初始化，在 DllMain 外载入插件。HighDPI 在前，其余按名称排序。只给 Text-Jump 提供内部文件接口。停用回跳后保留相同的存档目录，普通读写由 Windows 处理。
- Text-Jump 和原管理器共用 [original_adapter.c](../engine-rewind/hoshimemo-engine-rewind/original_adapter.c) 与快照核心。每次启动独立检查脚本，沿用 44 字节布局与第三版附加说明。用 `describe` 可导出当前作品的普通脚本声明。
- [启动会话](../engine-rewind/plugin-host/host_session.py)通过游戏进程持有的管道判断退出，避免汉化启动器先退出时提前关闭服务。仅在回跳启用时打开历史库。若白永路径无法用 CP932 往返转换，临时联接只用于启动器，存档和数据库按真实路径处理。

在 Windows 仓库根目录使用 Python 3.12、Zig 0.14.1 和解压的官方 Windows x86 Python 3.12 嵌入式运行时。替换下面的工具路径。1.13 发布时，工作流会另外构建七作管理器和 Steam 本篇插件，分别校验并生成 SHA-256 清单。

```powershell
$zig = 'C:\tools\zig\zig.exe'
$embed = 'C:\tools\python-3.12-embed-win32'
python engine-rewind/plugin-host/build.py $zig $embed dist/host
python engine-rewind/tests/test_host_session.py
$zip = (Get-ChildItem dist/host/FVP-Plugin-Host-*.zip).FullName
python engine-rewind/tests/verify_host.py $zip
```

在最后一行追加一个或多个原版汉化游戏目录，可验证独立副本安装、重复安装、插件升级与回退、错误清单、脚本兼容说明和原文件还原。额外加 `--startup $zig` 会在独立测试目录实际启动已核对的原引擎，再加 `--loader` 可经过原汉化启动器。测试专用的最后一个插件在进入游戏界面前结束测试进程。该插件不随包分发，测试不需要 CG、剧情对话或用户存档。

## 七作版和 Steam 插件如何共用代码

[回跳核心](../engine-rewind/hoshimemo-engine-rewind/engine_rewind.c)负责历史行、图标命中、序列化时机、读档排队和分支截断。[接口](../engine-rewind/hoshimemo-engine-rewind/rewind_core.h)传入原生调用、宿主状态、脚本布局和读档方式。[配置表](../engine-rewind/hoshimemo-engine-rewind/profiles.c)保存各引擎的原生入口、变量总数和预览编码。两种入口都只读 HCB，服务端共用[快照协议](../engine-rewind/hoshimemo-engine-rewind/service_api.py)、分块存储和存档关联。

| 项目 | 七作版 | Steam 星忆本篇插件预览版 |
| --- | --- | --- |
| 加载 | [原引擎适配器](../engine-rewind/hoshimemo-engine-rewind/original_adapter.c)在 DLL 装载时检查并接入 | [插件入口](../engine-rewind/steam-plugin/entry.c)由中文宿主调用，游戏目录内保留原 EXE 和脚本 |
| 历史窗口 | 在回调注册前接入 | [Steam 适配器](../engine-rewind/steam-plugin/steam_adapter.c)在主线程确认已注册的三个回调，核对名称、参数和原始入口 |
| 快照恢复 | 原版文件接口桥接 | 仅在已排队的回跳读档中交给引擎内存快照，普通存读档继续使用游戏文件接口 |
| 运行环境 | 管理器附带运行时和启动入口 | 插件子目录附带独立运行时，每个游戏进程单独启动服务，游戏退出时一并结束 |
| 历史库 | 游戏副本的 `.rwbench` | 本机用户的 `LocalAppData`，按 Steam 应用、语言和脚本版本隔离 |

### 构建和验证独立插件

使用 Windows、Zig 0.14.1、Python 3.12 和解压后的 Python 3.12 **win32 embeddable** 运行时。在仓库根目录打开 PowerShell，将下方两个路径改成自己的工具位置。构建和模拟测试均不需要游戏资源。

```powershell
$zig = 'C:\tools\zig\zig.exe'
$runtime = 'C:\tools\python-3.12-embed-win32'
python engine-rewind/build_plugin.py $zig $runtime dist/steam-plugin.zip
python engine-rewind/tests/verify_steam.py $zig dist/steam-plugin.zip
```

可加 `--exe` 和 `--script` 指向 Steam HD 原版 EXE 与普通版中文脚本，加 `--legacy` 指向旧回跳脚本。测试在临时目录校验文件、加载插件、检查错误路径。模拟引擎使用合成回调和占位数据，检查回跳、语音点击、菜单分页、存档关联及服务退出，不运行游戏。实机测试还需按[插件说明](../engine-rewind/steam-plugin/README.md)进入游戏核对。七作管理器仍单独通过 `build_release.py` 和 `build_player.py` 构建。

七作管理器可以用 `python engine-rewind/tests/verify_manager.py dist/FVP-Text-Jump.cmd` 检查载荷和启动菜单。在命令末尾追加一个或多个未装回跳的中文版游戏目录时，测试会将所需文件复制到临时目录，再执行安装、重复安装、启动前校验和卸载，检查原文件和模拟存档是否保持不变。不会运行游戏。

## 1.13 动态定位与兼容说明

脚本和 DLL 的[兼容说明格式](rewind-v3.md)由三个项目共同使用。脚本旁的说明只参与交叉校验。实际传入 DLL 的位置始终来自引擎端独立验证的脚本布局。

运行 `python engine-rewind/tests/verify_spec.py --help` 查看跨仓库测试参数。提供 hcb 分支目录、解压出的 RFVP 播放器和七作样本目录，可以验证前两版兼容性、第三版区段、地址移动和错误说明回退。追加 `--steam` 和本篇普通、回跳两份脚本的路径，可同时检查 Steam 插件声明。

1. [解析器](../engine-rewind/hoshimemo-engine-rewind/rewind_layout.py)按 HCB 指令宽度建立边界表，跳过字符串操作数。按作品核验元数据和入口，再交叉检查两处历史写入、提交、五行命中、点击与语音分支。每行的返回地址、选中行和两张表的变量编号分别取自脚本。
2. 对白和历史区段按指令结构校验。区段内跳转换算成相对位置，外部目标校验边界并保留相同目标的对应关系。只允许已知形态的行间填充和历史变量重排。各作品仍依赖经过验证的相对结构、系统调用编号和引擎版本。
3. 动态识别失败时，只有原元数据起点、三个区段的完整摘要及所有固定入口的指令边界均匹配，才允许使用旧布局。仍无法确认时，七作管理器停止安装或启动，Steam 插件放弃接管。插件在此之前还会核对普通中文脚本的完整摘要。
4. 七作通过子进程环境变量 `FVP_REWIND_LAYOUT` 发送十六进制数据，Steam 通过会话管道的 `P` 请求读取二进制数据。两者均为 11 个小端无符号 32 位整数，依次为来源（1 动态、2 固定）、变量总数、五个行地址、点击地址、选中行、槽位表和历史序号表。原生端再核验数量、位置顺序和变量范围。

设置环境变量 `FVP_HCB_DIRS` 为用分号分隔的七个样本目录后，运行 `python engine-rewind/hoshimemo-engine-rewind/test_script_layout.py -v`。此测试仅在内存中移动代码、调整行距和变量编号，检查错误行与重复入口会被拒绝。未提供目录时跳过实物样本测试。

## 七作原引擎的版本约束与固定位置回退

### 兼容范围

1.13 对前五作的中文脚本（文件名以点开头）及白永本篇、Finale 的 HCB 优先执行动态定位。动态定位失败时再检查已知版本的关键区段和指令边界。下表列出回退基线，动态解析得到的实际位置可以不同。

- 白永两作仍需对应的 FHD 引擎及 CHS 移植汉化。请保留原 HCB 文件名，勿将 `-CN.chb` 改名。单独的 `-CN.exe` 和 `-CNtest.exe` 不在支持范围内。
- 引擎 EXE、前五作的日文 HCB、汉化加载器及配套组件仍需完整匹配。
- 如果提示代码段边界、对话、历史窗口或元数据不匹配，请反馈作品、汉化版本及完整报错（含文件名和 SHA-256）。无需上传游戏文件。

### 脚本校验细节

[布局表](../engine-rewind/hoshimemo-engine-rewind/script_layout.py)记录每作的三个区段及其独立 SHA-256。若文件整体摘要不一致，读取开头四字节的小端整数，要求它等于元数据起点。确认文件长度覆盖所有区段后，分别比较对话代码、历史窗口代码及元数据。表中范围含起点、不含终点。前五作沿用原区间，白永两作按各自的 HCB 定位。

| 脚本 | 对话 | 历史窗口 | 元数据 |
| --- | --- | --- | --- |
| WhiteEternity.hcb | 0x5C2BF–0x5CC73 | 0x9F375–0x9FA72 | 0x4FD1B1–0x4FD9BB |
| AstralAirFinale.hcb | 0x72775–0x73129 | 0xBD56C–0xBDC69 | 0x2344BF–0x234CD1 |

关键区段一致仅说明这些固定位置与适配代码匹配，无法保证其他剧情代码未变。CMD 安装、重复安装和启动复查同一份布局。ZIP 版允许回退到通过校验的 `.fvp-jump.original`，生成副本后再次校验。整文件摘要不同的故障报告应同时附带具体失败区段。

## FHD 的 CHS 启动链

单文件管理器备份 CHS 和引擎 EXE，保留原启动器为 `FVP-Original-*`，在原 CHS 文件名放置 [服务入口](../engine-rewind/chs_entry.c)。服务校验对应 HCB、hook.ini、原启动器、字体和加载组件后，调用原 CHS。它通过 hook.ini 启动目标引擎，不需要 FVPLoaderGui。卸载恢复两个原始 EXE。旧 ZIP 副本安装方式请用生成的 BAT 启动。

| 作品 | 目标引擎 | 首行返回地址 | 点击返回地址 | 显示槽变量 | 历史年龄变量 |
| --- | --- | --- | --- | --- | --- |
| 本篇 | WhiteEternity_FHD.exe | 0x9F6C8 | 0x9F9E1 | 0x4DE | 0x4DB |
| Finale | AstralAir_FHD_Finale.exe | 0xBD8BF | 0xBDBD8 | 0x522 | 0x51F |

两作不改 HCB。内存模式只在快照准备好时临时接管 820 槽，避免占用 Finale 剧情需要写入的 s856.bin 等原生存档。

## F7 中文预览

CHS 的脚本文本使用 CP932 字节和定制字体。直接以 GBK 解码会让系统菜单显示乱码。引擎先按 CP932 解码，再查找对应字体的字符映射。本篇 `snow.ttf` 对应 1,148 项，Finale 的 `snow_fd.ttf` 对应 947 项。两张表根据字体 cmap 中共用字形的字符对生成，按源字符排序，预览时二分查找。其他五作沿用 CP936。

转换只作用于新快照的预览标签，保留原剧本文字、历史索引和存档正文。测试版已保存的乱码标签不会自动重建。[映射表](../engine-rewind/hoshimemo-engine-rewind/chs_labels.h) · [标签转换](../engine-rewind/hoshimemo-engine-rewind/engine_rewind.c)

## 从一句台词到回跳点

安装器核对所选配置中的引擎、脚本和汉化组件，调整引擎 EXE 的导入表。中文启动脚本启动快照服务并调用汉化加载器。引擎加载补丁 DLL 时校验挂接点原值。中文脚本内容保持原样，脚本按上面的规则校验。[安装器](../engine-rewind/install.py) · [引擎适配与哈希](../engine-rewind/hoshimemo-engine-rewind/engine_lab.py)

1. 原生历史函数写入台词时，DLL 标记当前历史槽并设置快照请求。遇到正在读写存档的情况由帧回调协调。旧版 100 毫秒等待会在 Ctrl 快进时跨过多句。
2. 引擎在脚本让出执行后调用原生序列化函数。DLL 复制这次生成的快照，分配单调递增的编号，并绑定当前历史槽。历史环覆盖槽位时清除旧绑定，相同文本可以对应不同快照。
3. 点击正文后，回调解析可见行、滚动后的显示槽和台词年龄，按 `(当前历史槽 + 100 - 年龄) % 100` 取出编号。恢复请求在帧回调进入原生读档队列，共用适配槽 820。回跳完成后丢弃该点之后的快照。普通读档先清理当前行绑定，再按实际存档内容查找关联历史。退出会话释放工作内存。[点击与帧回调](../engine-rewind/hoshimemo-engine-rewind/engine_rewind.c)

## 中文历史窗口适配

DLL 调用引擎的图元命中检测，识别五个可见行以及两组图标。选择头像或喇叭时沿用原生语音操作。正文点击在所选行读取 `InputGetDown` 时处理，避免依赖当帧是否重新执行鼠标悬停检测。下表的 PC 是已验证中文 HCB 中系统调用的**返回偏移**，不能直接套用到其他脚本版本。

| 作品 | 首行命中检测 PC | 激活行输入 PC | 显示槽 / 年龄全局表 |
| --- | --- | --- | --- |
| 星空的记忆 HD | `0x805CC` | `0x808E5` | 987 / 984 |
| 星空的记忆 EH HD | `0x8614D` | `0x86466` | 988 / 985 |
| 五彩斑斓的世界 HD | `0x69162` | `0x6947B` | 929 / 926 |
| 五彩斑斓的曙光 HD | `0x7976A` | `0x79A83` | 1041 / 1038 |
| 映入红瞳的世界 HD | `0x79FB8` | `0x7A2D1` | 1070 / 1067 |

## 内存预算与恢复

后台线程把引擎序列化后的完整快照交给内存 SQLite 服务。服务按内容切成 2 至 16 KiB 的块，以 SHA-256 标识相同块，并用 zlib 压缩。每个回跳点记录块顺序，多个快照可共享同一块。恢复时按顺序重组数据并校验。仍在压缩队列里的点也可从原始缓冲恢复。[内存队列与 F7 菜单](../engine-rewind/hoshimemo-engine-rewind/snapshot_memory.c) · [分块、校验与淘汰](../engine-rewind/hoshimemo-rewind/rewind_store.py)

压缩存储预算为 32 MiB，待压缩快照队列预算为 40 MiB。超过相应预算时淘汰较早的点，引用数归零的块随之释放。两个预算分别约束存储和队列，游戏进程、Python、SQLite 和临时恢复缓冲还会占用额外内存。原生历史环有 100 个位置。F7 则按保留的快照分页，每页 32 条。快速经过、尚未序列化或已淘汰的点无法恢复。

## 验证范围

《星空的记忆 HD》已由玩家复测此次快进与点击修复。FHD 的 CHS 启动和卸载还原已验证，玩家已反馈回跳和 F7 修复测试通过。各作重启后读档回跳仍需逐作验证。复测时可分别尝试连续 Ctrl 快进后点击早几行、鼠标停在同一行后单击、滚动历史后点击，以及在带语音的行分别点图标和正文。

## 普通存档关联历史（自 1.10 起）

普通存档写入前记录旧内容摘要。文件关闭后等待快照队列提交，将新存档 SHA-256、快照序列、标签和 100 项历史环绑定一起保存。SQLite 事务提交关联关系和共享块，覆盖或删除槽位时回收独占块。独立的 256 MiB 预算按整份存档历史淘汰。重启后在普通读档完成时按摘要重新装入工作库，恢复 F7 索引和行绑定。备份时同时保留游戏存档和 .rwbench/history.sqlite3。

[存档历史实现](../engine-rewind/hoshimemo-engine-rewind/save_history.py) · [跨进程回归测试](../engine-rewind/hoshimemo-engine-rewind/test_save_history.py)

## 1.13 单文件管理器

CMD 在临时目录展开内置 Python 运行时、编译后的管理模块和七作 DLL，并核对内置载荷摘要。安装时根据游戏 EXE 选择配置，校验脚本和汉化组件，将原文件备份、文件摘要及启动服务放入游戏目录的 `.fvp-text-jump`。随后逐个原子替换引擎 EXE、RWBench.dll 和汉化启动脚本。卸载前先核对当前文件及备份摘要；遇到外部改动会保留现场。存档与历史库位于管理器备份目录之外。旧 ZIP 仍使用独立游戏副本。[管理器实现](../engine-rewind/player.py) · [玩家包构建](../engine-rewind/build_player.py)
