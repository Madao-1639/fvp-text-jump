# FVP 文本回跳补丁

**纯 AI 代码，无人工审查。**

为支持的 FVP 视觉小说增加历史文本回跳，每作最多保留 64 个回跳点。补丁复用游戏的存读档功能，修改本地 HCB，并在安装前校验脚本版本和备份。卸载会恢复原脚本。

## 下载与使用

从 [Releases](../../releases) 下载统一管理器或对应游戏的独立补丁。ZIP 文件名在下列名称后附加发行版本号。版本记录见[更新日志](CHANGELOG.md)。

| 下载包 | 适用游戏 |
| --- | --- |
| `fvp-text-jump-manager` | 管理八作，并可尝试识别同结构的兼容 HCB |
| `fvp-text-jump-sakura-moyu` | 樱花萌放 |
| `fvp-text-jump-hoshimemo-hd` | 星空的记忆 HD |
| `fvp-text-jump-hoshimemo-eh-hd` | 星空的记忆 Eternal Heart HD |
| `fvp-text-jump-iroseka-hd` | 五彩斑斓的世界 HD |
| `fvp-text-jump-white-eternity-fhd` | 星辰恋曲的白色永恒 FHD 本体 |
| `fvp-text-jump-white-eternity-finale-fhd` | 星辰恋曲的白色永恒 Finale FHD |
| `fvp-text-jump-irohika-hd` | 五彩斑斓的曙光 HD |
| `fvp-text-jump-akaseka-hd` | 映入红瞳的世界 HD |

**统一管理器**。解压到单独文件夹，把它和游戏文件夹放在同一级。关闭游戏后运行 `管理补丁.cmd`。按 **I** 安装或升级，按 **U** 卸载。输入一个序号可操作单作，输入 `1,3` 可批量操作第 1、3 作，输入 `*` 可选择当前列表中的全部游戏。按 **A** 可直接安装或升级全部，按 **D** 可添加其他位置的游戏。

**独立补丁**。把 ZIP 里的整个补丁文件夹放到对应游戏目录下，双击 `安装.cmd`。卸载时关闭游戏，再运行同目录的 `卸载.cmd`。请保留安装时生成的原脚本备份。

樱花萌放用 `SakuraChs.exe` 启动，五部 HD 游戏用各自的 `_StartGameZH.bat`。星辰恋曲的白色永恒 FHD 本体用 `WhiteEternityCHS.exe`，Finale 用 `WhiteEternityFD_CHS.exe`。在游戏历史记录里点击画面中线右侧的高亮行回跳，左侧仍可重播语音。

旧存档可继续读取。从 1.01 以前的补丁升级《星空的记忆 HD》《星空的记忆 Eternal Heart HD》或《五彩斑斓的世界 HD》时，回跳点从接下来读到的台词开始重建。第 65 个点会覆盖最早的点。回跳专用槽为 `s600.bin` 至 `s663.bin`。若这些槽已有非本补丁的存档，安装器会提示。

## HCB 自动识别

在管理器按 **D** 选择游戏目录。自动识别目前适用于同结构的 FVP HD 版本，目录需包含 `_StartGameZH.bat`、FVPLoader、原版 HCB 和对应的汉化 HCB。工具通过对话、历史、存读档字节码结构和汉化跳转进行匹配，通过后再选择安装。其他结构需要额外适配。

预置补丁的安装和卸载使用 Windows PowerShell。自动识别需要 Python 3.9 或更新版本，管理器会从 `PATH` 查找 Python，或通过 Windows 的 `py -3` 启动。可用 `-PythonPath` 优先指定解释器，例如从命令行执行 `管理补丁.cmd -PythonPath "C:\Python313\python.exe"`。

## 开发与反馈

回跳原理以《樱花萌放》为例，附补丁前后的 HCB 字节码、控制流 IR 和反编译命令。[查看技术文档](docs/hcb-text-jump.md)

- `manage.ps1` 负责识别、安装和卸载。
- `auto.py` 负责 HCB 结构匹配。已验证的函数签名位于 `hd-signatures.json`。
- `build_hd.py`、`build_sakura.py` 和 `ring.py` 构建字节码差分。`profiles.json` 保存可直接使用的预置差分。
- `python package_release.py` 根据预置差分生成统一管理器和各作独立下载包。
- 执行 `python build.py --workspace <游戏所在目录>` 可重建预置差分。只重建两部 FHD 时加上 `--fhd-only`，或用 `--only .irohika.hcb .akaseka.hcb` 只重建新增两作。目录名称见构建脚本。

欢迎开 Issue 或提交 PR。反馈兼容性问题时，请提供游戏名称、版本、汉化入口、HCB 的 SHA-256 和复现步骤。请勿在 Issue 中上传游戏脚本、资源或存档。

本项目发布补丁工具和字节码差分。运行需要用户自己的游戏文件。项目源码按 MIT 许可证发布。

## 致谢

- [vn-tools/fvp-tools](https://github.com/vn-tools/fvp-tools)，FVP 工具与 HCB 格式参考。
- [xmoezzz/rfvp](https://github.com/xmoezzz/rfvp)，FVP 引擎行为与脚本机制参考。
- [xmoezzz/FVPLoader](https://github.com/xmoezzz/FVPLoader)，中文启动入口与汉化加载方式参考。
