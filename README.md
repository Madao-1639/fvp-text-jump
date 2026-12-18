# 前言

本项目无 [FAVORITE HD作品多合一补丁](https://github.com/NovaJack-debug/Favorite-HD-RFVP-Patch) 的多种优化如 文本可缩放且带有自适应阴影 立绘可缩放拖动旋转等功能，如有更多功能需要不建议使用本项目。本项目对比 [FAVORITE HD作品多合一补丁](https://github.com/NovaJack-debug/Favorite-HD-RFVP-Patch) 的优势仅有完全兼容原版存档一项。

# 1.12 引擎层文本回跳

**纯 AI 代码，无人工审查。** 适用于指定中文版的《星空的记忆 HD》、《星空的记忆 Eternal Heart HD》、《五彩斑斓的世界 HD》、《五彩斑斓的曙光 HD》、《映入红瞳的世界 HD》、《星辰恋曲的白色永恒 FHD》和《星辰恋曲的白色永恒 Finale FHD》。

在游戏自带的历史窗口左键点台词正文可回到该句，点人物头像或喇叭图标可重播原声。按 **F7** 可浏览本次游玩保留的快照，每页 32 条。旧的固定 64 条上限已取消，实际保留数量取决于台词之间的状态变化和内存预算。

## 兼容范围

七作安装和启动时先核对 HCB 的 SHA-256。若整份文件有变化，前五作的中文脚本（文件名以点开头）及白永本篇和 Finale 的 HCB 还可以通过关键区段校验。只改译文、未移动关键代码的版本有机会直接使用。

- 白永两作仍需对应的 FHD 引擎及 CHS 移植汉化。请保留原 HCB 文件名，勿将 `-CN.chb` 改名。单独的 `-CN.exe` 和 `-CNtest.exe` 不在支持范围内。
- 引擎 EXE、前五作的日文 HCB、汉化加载器及配套组件仍需完整匹配。
- 如果提示代码段边界、对话、历史窗口或元数据不匹配，请反馈作品、汉化版本及完整报错（含文件名和 SHA-256）。无需上传游戏文件。

FHD 安装后可直接双击本篇的 `WhiteEternityCHS.exe` 或 Finale 的 `WhiteEternityFD_CHS.exe`。同名入口会先启动回跳服务，再调用保留的原 CHS 启动器。也可使用 `_StartGameZH.bat`。退出游戏后再关闭服务窗口。不要直接启动 `FVP-Original-*` 或底层引擎 EXE。

## 安装、启动与卸载

[下载单文件管理器 FVP-Text-Jump.cmd](https://github.com/NovaJack-debug/fvp-text-jump/releases/download/1.12/FVP-Text-Jump.cmd)。管理器自带运行时，直接使用原目录的游戏资源。

1. 退出游戏和回跳服务。已装 1.10 或 1.11 的用户先用旧管理器选 **3** 卸载，再安装 1.12。将 CMD 放在游戏 EXE 旁，双击后选 **1 自动安装**。也可以从其他位置运行 CMD，选 **2 手动安装** 并输入游戏目录。
2. FHD 两作可使用上面的 CHS 入口。所有作品也可用游戏目录里的 `_StartGameZH.bat` 进入游戏。游玩期间保留控制台，退出游戏后再关闭。
3. 卸载时关闭游戏和控制台，运行管理器选 **3 手动卸载**。管理器按备份恢复原文件，保留普通存档和 `.rwbench/history.sqlite3`。
4. 从旧 ZIP 副本版迁移时，请选择原始汉化游戏目录安装。旧副本的存档和回跳数据库可继续保存在旧目录。Release 中的 ZIP 供需要旧副本安装方式的用户使用。

## 普通存档关联历史

推进几句，在普通槽位手动存档。下次启动后读入这个存档，再打开历史窗口或按 F7，即可访问保存时仍保留的回跳点。最后一次保存之后的台词随会话结束释放。旧版创建的存档仍可读取，首次用新版重新写入后才有关联历史。

每个游戏副本的 000–799 号普通存档共享 256 MiB 磁盘预算。超过预算会淘汰最早保存的一份回跳历史，普通存档仍可读取。

## 验证范围

1.12 在七作的本地脚本副本中分别等长替换一个字，验证了 CMD 安装、重复安装、启动前检查、卸载还原及 ZIP 版校验。修改历史窗口代码或汉化组件时会拒绝启动。测试未进入剧情，其他汉化版本仍需按实际文件核对。

FHD 两作的 CHS 启动、安装和卸载还原已验证。玩家已反馈回跳和修复后的 F7 中文预览测试通过。跨进程自动测试覆盖历史恢复、行绑定、两个槽位共享数据、覆盖、摘要不匹配和删除回收。《五彩斑斓的曙光 HD》和《映入红瞳的世界 HD》已验证中文加载器启动和 DLL 加载。两作剧情回跳落点，以及原五作在游戏内手动存档、重启、读档后的回跳仍待逐作实测。

[技术文档与适配表](https://github.com/NovaJack-debug/fvp-text-jump/blob/1.12/docs/engine-rewind.md) · [正式版下载](https://github.com/NovaJack-debug/fvp-text-jump/releases/tag/1.12)

本仓库的 `main` 维护引擎 DLL 和快照服务。旧版 HCB 管理器、各作脚本差分和字节码文档在 [hcb 分支](https://github.com/NovaJack-debug/fvp-text-jump/tree/hcb)，玩家可继续下载 [1.06 稳定版](https://github.com/NovaJack-debug/fvp-text-jump/releases/tag/1.06)。

## 从源码构建

使用 Zig 0.14.1 及解压的 Windows x86 Python 3.12.10 嵌入式运行时，在仓库根目录运行以下命令。

```powershell
python engine-rewind/build_release.py <zig.exe路径> <嵌入式Python目录> fvp-engine-rewind-1.12.zip
py -3.12 engine-rewind/build_player.py fvp-engine-rewind-1.12.zip FVP-Text-Jump.cmd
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
