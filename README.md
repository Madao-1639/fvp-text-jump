# FVP 文本回跳补丁

**纯 AI 代码，无人工审查。**

为支持的 FVP 视觉小说增加历史文本回跳，每作最多保留 64 个回跳点。补丁复用游戏的存读档功能，修改本地 HCB，并在安装前校验脚本版本和备份。卸载会恢复原脚本。

## 下载与使用

从 [Releases](../../releases) 下载统一管理器或对应游戏的独立补丁。ZIP 文件名在下列名称后附加发行版本号。版本记录见[更新日志](CHANGELOG.md)。

| 下载包 | 适用游戏 |
| --- | --- |
| `fvp-text-jump-manager-local-hd-7games-huohua` | 七作直接安装汉化及回跳，同时支持普通管理器的增量功能 |
| `fvp-text-jump-manager` | 管理八作，并可尝试识别同结构的兼容 HCB |
| `fvp-text-jump-sakura-moyu` | 樱花萌放 |
| `fvp-text-jump-hoshimemo-hd` | 星空的记忆 HD |
| `fvp-text-jump-hoshimemo-eh-hd` | 星空的记忆 Eternal Heart HD |
| `fvp-text-jump-iroseka-hd` | 五彩斑斓的世界 HD |
| `fvp-text-jump-white-eternity-fhd` | 星辰恋曲的白色永恒 FHD 本体 |
| `fvp-text-jump-white-eternity-finale-fhd` | 星辰恋曲的白色永恒 Finale FHD |
| `fvp-text-jump-irohika-hd` | 五彩斑斓的曙光 HD |
| `fvp-text-jump-akaseka-hd` | 映入红瞳的世界 HD |

**统一管理器**。解压到单独文件夹，把它和游戏文件夹放在同一级。关闭游戏后运行 `管理补丁.cmd`。按 **I** 增量安装或升级，按 **U** 卸载。输入一个序号可操作单作，输入 `1,3` 可批量操作第 1、3 作，输入 `*` 可选择当前列表中的全部游戏。按 **A** 对全部已识别游戏执行增量安装，按 **D** 添加其他位置的游戏。

**独立补丁**。把 ZIP 里的整个补丁文件夹放到对应游戏目录下，双击 `安装.cmd`。卸载时关闭游戏，再运行同目录的 `卸载.cmd`。请保留安装时生成的原脚本备份。

**校验并启动**。管理器按 **L** 选择一部游戏，或双击独立补丁内的 `启动补丁.cmd`。工具核对当前 HCB 与已安装补丁的 SHA-256。对于 FVPLoader 汉化，工具还检查同目录的游戏程序和启动配置，再从该目录启动。

## 直接安装汉化与文本回跳

在统一管理器按 **T**，选择《星空的记忆 HD》《星空的记忆 Eternal Heart HD》《五彩斑斓的世界 HD》《五彩斑斓的曙光 HD》或《映入红瞳的世界 HD》的游戏目录。普通版还需选择原始的「星空のメモリアHD & いろとりどりのセカイHD 中文化補丁 2.2.7z」。管理器验证游戏底版，并装入「汉化＋文本回跳」HCB、配套启动器、游戏程序、字体文件和汉化图像。兼容的日文原版目录可以直接安装，已经有兼容汉化时也可按 **I** 增量安装。

直接安装和卸载需要 Python 3.9 或更新版本，解压使用 Windows 的 `tar.exe`。字体文件在游戏的 `font` 目录，字体安装和游戏内选择请按随附的汉化说明操作。启动用 **L**。按 **U** 恢复安装前的文件，原先不存在的汉化文件会移除。安装过程中断也可用 **U** 恢复。请保留游戏目录下的 `.fvp-jump-direct` 备份记录。

本地内置版按 **T** 只需输入目标游戏目录，安装时直接使用包内预合成的 HCB。构建这版时，给 `package_release.py` 传入 `--embedded-hd-root <存放两部星空的记忆和五彩斑斓的世界 HD 的目录>` 和 `--hd-translation-pack <2.2 汉化原包>`。构建器保留前三作的本机兼容汉化，并从原包取出《曙光 HD》和《映入红瞳的世界 HD》的汉化资源。后两作安装时会检查目标日文 HCB 的字节码布局。

构建时加上 `--astral-huohua-main <本篇 ZIP>` 和 `--astral-huohua-finale <Finale 7z>`，可加入两部 FHD 的离民移植补全汉化，保留各自的中文界面和视频。编包时可用 `--seven-zip` 指定 7-Zip。玩家按 **T** 选择各自的游戏目录后，管理器校验日文 HCB，从游戏自带的 `graph_bs.bin` 准备立绘，并写入指向当前游戏的 FVPLoader 字体配置。按 **L** 通过 FVPLoader 启动，按 **U** 恢复。汉化文本来自 X'moe 汉化组，由 huohua_离民移植、KanadeKuro 补全。已有兼容汉化也可以用 **I** 增量安装。

七作内置版约 582 MiB，新增的三段 WMV 视频约 501 MiB，中文界面图像约 41 MiB。按需下载普通管理器或旧的较小内置包也可。 [1.06 发布页](../../releases/tag/1.06)

`--astral-translation-pack <移植汉化修正补丁.rar>` 也可构建本篇轻量版，用 `WhiteEternity_FHD-CN.exe` 直接启动。

使用 `--astral-ui-pack <UI 与视频补全版 ZIP>` 构建另一种本篇内置版，包含 X'moe 汉化组、jyxjyx1234／ALyCE 移植及 KanadeKuro 补全的 `WhiteEternity.bch`、界面、视频、字体和启动文件。该版本使用 `WhiteEternityCHS.exe` 启动，游戏路径需要使用 ASCII 字符。两种本篇内置版各使用独立的管理器压缩包。 [UI 与视频补全版](https://www.moyu.moe/resource/6109)

樱花萌放用 `SakuraChs.exe` 启动，五部 HD 游戏用各自的 `_StartGameZH.bat`。星辰恋曲的白色永恒 FHD 本体用 `WhiteEternityCHS.exe`，Finale 用 `WhiteEternityFD_CHS.exe`。在游戏历史记录里点击台词行回跳，点在行首的角色头像或扩音器图标上则重播语音。

旧存档可继续读取。从 1.01 以前的补丁升级《星空的记忆 HD》《星空的记忆 Eternal Heart HD》或《五彩斑斓的世界 HD》时，回跳点从接下来读到的台词开始重建。第 65 个点会覆盖最早的点。回跳专用槽为 `s600.bin` 至 `s663.bin`。若这些槽已有非本补丁的存档，安装器会提示。

## HCB 自动识别

在管理器按 **D** 选择游戏目录，通过识别后按 **I** 安装。对于同结构的 FVP HD 版本，工具读取 `_StartGameZH.bat`、原版 HCB 和实际加载的汉化 HCB，通过对话、历史、存读档字节码结构和汉化跳转进行匹配。安装以本机汉化 HCB 为底稿生成合并后的 HCB，保留玩家使用的译文。

《樱花萌放》预置支持原先的汉化版本和 v0.2.0_0222_fix1。管理器可识别这两种布局中只改动等长非 ASCII 文本的变体，并保留各版本原有的 `patch.dat` 和 `SakuraChs.exe` 配合运行。其他代码布局或启动方式需要单独适配。

预置补丁的安装和卸载使用 Windows PowerShell。自动识别需要 Python 3.9 或更新版本，管理器会从 `PATH` 查找 Python，或通过 Windows 的 `py -3` 启动。可用 `-PythonPath` 优先指定解释器，例如从命令行执行 `管理补丁.cmd -PythonPath "C:\Python313\python.exe"`。

## 开发与反馈

技术文档包括《樱花萌放》补丁前后的 HCB 字节码、控制流 IR、反编译命令，以及 1.06 的本篇和 Finale CHB 变更与内置安装流程。[查看技术文档](docs/hcb-text-jump.md)

- `manage.ps1` 负责识别、安装和卸载。
- `auto.py` 负责 HCB 结构匹配。已验证的函数签名位于 `hd-signatures.json`。
- `build_hd.py`、`build_sakura.py` 和 `ring.py` 构建字节码差分。`profiles.json` 保存可直接使用的预置差分。
- `python package_release.py` 根据预置差分生成统一管理器和各作独立下载包。
- 执行 `python build.py --workspace <游戏所在目录>` 可重建预置差分。只重建两部 FHD 时加上 `--fhd-only`，或用 `--only .irohika.hcb .akaseka.hcb` 只重建新增两作。目录名称见构建脚本。
- 重建《樱花萌放》v0.2.0 差分时，可在 `--only Sakura.hcb` 后加 `--sakura-v020-hcb <v0.2.0 的 Sakura.hcb>`。
- 重建 2.2 汉化的直接安装配置时，用 `--hd-translation-dir <解压后的汉化包目录>`，并让 `--workspace` 指向存放三部已验证游戏底版的目录。

欢迎开 Issue 或提交 PR。反馈兼容性问题时，请提供游戏名称、版本、汉化入口、HCB 的 SHA-256 和复现步骤。请勿在 Issue 中上传游戏脚本、资源或存档。

本项目发布补丁工具和字节码差分。运行需要用户自己的游戏文件。项目源码按 MIT 许可证发布。

## 致谢

- [vn-tools/fvp-tools](https://github.com/vn-tools/fvp-tools)，FVP 工具与 HCB 格式参考。
- [xmoezzz/rfvp](https://github.com/xmoezzz/rfvp)，FVP 引擎行为与脚本机制参考。
- [xmoezzz/FVPLoader](https://github.com/xmoezzz/FVPLoader)，中文启动入口与汉化加载方式参考。

## 友情链接

- [樱花萌放高清化及体验优化补丁](https://github.com/NovaJack-debug/Sakura-1440p-patch)
