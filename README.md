# FVP 文本回跳 1.13

在原版 FVP 引擎中点击历史正文回到该句，或按 F7 从快照中选择。沿用原引擎的存读档方式。需要高清渲染、字号调节和立绘鉴赏增强的玩家可使用 [Favorite HD RFVP](https://github.com/NovaJack-debug/Favorite-HD-RFVP-Patch)，其中已包含独立的回跳功能。

**[下载 1.13](https://github.com/NovaJack-debug/fvp-text-jump/releases/tag/1.13)** · [更新日志](CHANGELOG.md) · [兼容范围和实现](docs/engine-rewind.md)

## 选择安装方式

每个游戏目录选择一种方式。升级时先退出游戏与服务，备份存档和 `.rwbench`。已装 1.12 或更早的单文件管理器时，先用原管理器选 **3** 卸载。

| 使用环境 | 文件与启动方式 |
| --- | --- |
| 七作原引擎中文版，推荐 | [FVP-Text-Jump.cmd](https://github.com/NovaJack-debug/fvp-text-jump/releases/download/1.13/FVP-Text-Jump.cmd)。放到游戏 EXE 旁，双击选 **1**。 |
| 需要独立副本 | [独立副本 ZIP](https://github.com/NovaJack-debug/fvp-text-jump/releases/download/1.13/fvp-engine-rewind-1.13.zip)。解压到游戏目录外，运行 `Install.cmd`。 |
| 七作插件宿主预览 | [完整宿主包](https://github.com/NovaJack-debug/fvp-text-jump/releases/download/1.13/FVP-Plugin-Host-0.1.0-preview.1-x86.zip)。双击 `FVP-Plugin-Host.cmd`，输入游戏目录并选 **1**，以后从 `FVP-Start.cmd` 启动。[管理与卸载](engine-rewind/plugin-host/README.md) |
| Steam 星忆本篇中文插件 | [HoshiPlugin Beta 3](https://github.com/NovaJack-debug/fvp-text-jump/releases/download/1.13/FVP-Text-Jump-Hoshi-Steam-0.1.0-beta.3.zip)。仅适用于 Madao 的 v0.2.0-beta.2 宿主和匹配的普通中文脚本。详见[安装说明](engine-rewind/steam-plugin/README.md)。 |

七作插件宿主内含 Text-Jump、HighDPI、WindowFix。默认只启用回跳。首次安装会备份并适配原引擎 EXE，保留原汉化入口和脚本。独立插件包用于单独更新。[插件开发接口](engine-rewind/plugin-host/SDK.md)

## 七作单文件版

**纯 AI 代码，无人工审查。** 适用于指定中文版的《星空的记忆 HD》、《星空的记忆 Eternal Heart HD》、《五彩斑斓的世界 HD》、《五彩斑斓的曙光 HD》、《映入红瞳的世界 HD》、《星辰恋曲的白色永恒 FHD》和《星辰恋曲的白色永恒 Finale FHD》。

在游戏自带的历史窗口左键点台词正文可回到该句，点人物头像或喇叭图标可重播原声。按 **F7** 可浏览本次游玩保留的快照，每页 32 条。旧的固定 64 条上限已取消，实际保留数量取决于台词之间的状态变化和内存预算。

## 兼容范围

1.13 支持[第三版回跳兼容说明](docs/rewind-v3.md)。管理器会核对普通脚本的作品、版本和关键区段，识别已安装的旧脚本回跳。说明缺失时仍按原流程检查脚本。Steam 插件包内另有自己的接口声明。

安装和启动时会从七作当前使用的 HCB 中定位历史窗口。译文长度变化导致代码移动时，只要对白、五行历史、点击和语音分支仍符合对应作品的结构，就能按新位置工作。遇到歧义时，只有旧版三个关键区段的摘要和指令边界都匹配才会使用固定位置。两种校验都失败时会提示原因并停止安装或启动。

请保留对应版本的游戏和汉化文件。无需安装旧 HCB 回跳补丁，也无需额外下载 JSON 文件。

- 白永两作仍需对应的 FHD 引擎及 CHS 移植汉化。请保留原 HCB 文件名，勿将 `-CN.chb` 改名。单独的 `-CN.exe` 和 `-CNtest.exe` 不在支持范围内。
- 引擎 EXE、前五作的日文 HCB、汉化加载器及配套组件仍需完整匹配。
- 如果提示代码段边界、对话、历史窗口或元数据不匹配，请反馈作品、汉化版本及完整报错（含文件名和 SHA-256）。无需上传游戏文件。

FHD 安装后可直接双击本篇的 `WhiteEternityCHS.exe` 或 Finale 的 `WhiteEternityFD_CHS.exe`。同名入口会先启动回跳服务，再调用保留的原 CHS 启动器。也可使用 `_StartGameZH.bat`。退出游戏后再关闭服务窗口。不要直接启动 `FVP-Original-*` 或底层引擎 EXE。

## 安装、启动与卸载

[下载单文件管理器 FVP-Text-Jump.cmd](https://github.com/NovaJack-debug/fvp-text-jump/releases/download/1.13/FVP-Text-Jump.cmd)。管理器自带运行时，直接使用原目录的游戏资源。

1. 退出游戏和回跳服务。已装 1.12 或更早单文件版的用户先用旧管理器选 **3** 卸载，再安装 1.13。将 CMD 放在游戏 EXE 旁，双击后选 **1 自动安装**。也可以从其他位置运行 CMD，选 **2 手动安装** 并输入游戏目录。
2. FHD 两作可使用上面的 CHS 入口。所有作品也可用游戏目录里的 `_StartGameZH.bat` 进入游戏。游玩期间保留控制台，退出游戏后再关闭。
3. 卸载时关闭游戏和控制台，运行管理器选 **3 手动卸载**。管理器按备份恢复原文件，保留普通存档和 `.rwbench/history.sqlite3`。
4. 从旧 ZIP 副本版迁移时，请选择原始汉化游戏目录安装。旧副本的存档和回跳数据库可继续保存在旧目录。Release 中的 ZIP 供需要旧副本安装方式的用户使用。

## 普通存档关联历史

推进几句，在普通槽位手动存档。下次启动后读入这个存档，再打开历史窗口或按 F7，即可访问保存时仍保留的回跳点。最后一次保存之后的台词随会话结束释放。旧版创建的存档仍可读取，首次用新版重新写入后才有关联历史。

每个游戏副本的 000–799 号普通存档共享 256 MiB 磁盘预算。超过预算会淘汰最早保存的一份回跳历史，普通存档仍可读取。

## 验证范围

七作均已通过独立副本的安装、重复安装、启动前检查及卸载还原。回归测试覆盖代码移动、变量重排、歧义拒绝、普通存档关联和读取失败。七作插件宿主已通过原汉化启动器的启动检查，测试在游戏主界面前结束。Steam 插件通过模拟宿主验证。仍需逐作验证游戏内点击、语音、F7 和跨启动读档。

[技术文档与适配表](https://github.com/NovaJack-debug/fvp-text-jump/blob/1.13/docs/engine-rewind.md) · [正式版下载](https://github.com/NovaJack-debug/fvp-text-jump/releases/tag/1.13)

本仓库的 `main` 维护引擎 DLL 和快照服务。旧版 HCB 管理器、各作脚本差分和字节码文档在 [hcb 分支](https://github.com/NovaJack-debug/fvp-text-jump/tree/hcb)，玩家可继续下载 [1.06 稳定版](https://github.com/NovaJack-debug/fvp-text-jump/releases/tag/1.06)。

## 从源码构建

使用 Zig 0.14.1 及解压的 Windows x86 Python 3.12.10 嵌入式运行时，在仓库根目录运行以下命令。

```powershell
python engine-rewind/build_release.py <zig.exe路径> <嵌入式Python目录> fvp-engine-rewind-1.13.zip
py -3.12 engine-rewind/build_player.py fvp-engine-rewind-1.13.zip FVP-Text-Jump.cmd
```

欢迎针对引擎版本向 main 提交 PR，HCB 修改请以 hcb 为目标分支。反馈点击问题时请附上作品、汉化版本、操作步骤，以及通过正文还是 F7 回跳。补丁代码采用 MIT 许可证。

## 致谢

- [vn-tools/fvp-tools](https://github.com/vn-tools/fvp-tools)，FVP 工具与 HCB 格式参考。
- [xmoezzz/rfvp](https://github.com/xmoezzz/rfvp)，FVP 引擎行为与脚本机制参考。
- [xmoezzz/FVPLoader](https://github.com/xmoezzz/FVPLoader)，中文启动入口与汉化加载方式参考。

## 友情链接

- [FVP 存档转换器](https://github.com/NovaJack-debug/FVP-Save-Bridge)
- [樱花萌放高清化及体验优化补丁](https://github.com/NovaJack-debug/Sakura-1440p-patch)
- [FAVORITE HD作品多合一体验优化补丁](https://github.com/NovaJack-debug/Favorite-HD-RFVP-Patch)

[返回 FVP 补丁项目导航](https://github.com/NovaJack-debug/FVP-Project-Hub)
