# FvpPlugin ABI 1

适用于本包七作原引擎 x86 宿主。Madao 的 Steam HoshiPlugin 使用另一套接口。宿主只加载已通过管理器添加且启用的插件。DLL 具有进程内的全部权限，请审核来源。插件之间没有进程级崩溃隔离。

## 目录及清单

一个插件目录只需 `plugin.json` 和 `<id>.plugin.dll`。使用 UTF-8 编写清单，字段和示例一致。将摘要替换为每次编译所得文件的真实 SHA-256，将 games 改成已验证的作品。只支持 Windows x86 DLL，单个文件最大 32 MiB，最多安装 16 个插件。

```json
{
  "id": "MyPlugin",
  "version": "0.1.0",
  "interface": "FvpPlugin",
  "abi_version": 1,
  "arch": "x86",
  "games": ["hoshimemo-hd"],
  "sha256": "替换为64位小写十六进制摘要"
}
```

作品 ID 为 `hoshimemo-hd`、`hoshimemo-eh-hd`、`iroseka-hd`、`irohika-hd`、`akaseka-hd`、`astralair-fhd`、`astralair-finale-fhd`。插件名以英文字母开头，后面可用英文字母、数字、短横线和下划线，最长 32 个字符。请避开内置插件名和 Windows 设备名。

## 原生入口

包含 [fvp_plugin.h](fvp_plugin.h)，导出未修饰名称 `FvpPlugin_Init`，调用约定为 `__cdecl`。可直接参考 [高 DPI 示例](high_dpi.c) 和 [窗口修正示例](window_fix.c)。

- 宿主在主线程进入 WinMain 前初始化一次，在 DllMain 外加载。HighDPI 优先，其余按插件名排序。请先检查 ABI、结构尺寸、插件 ID 和作品，再启动功能。
- 返回 0 表示就绪。返回非零值表示插件放弃初始化，请在返回前自行撤销部分改动。DLL 保持装载直至进程结束，不支持运行中替换。函数返回失败不阻断其他插件。
- `game_root` 是当前会话的宽字符路径，可能是临时联接。不要将它用作长期的存档标识。宿主提供的字符串在进程退出前有效。不要读写 `reserved`，该字段由内置快照模块使用。
- 日志用 `host->log(host->plugin_id, "event")`。请传简短 ASCII 状态，勿记录台词或存档。DLL 使用绝对路径加载，额外依赖只从系统目录解析。请静态链接私有依赖。
- 通用插件不需要 HCB、回跳地址或 Python 接口。只有 Text-Jump 需要引擎确认过的 44 字节布局和快照服务。

### 从示例编译

在包含本文件的目录打开 PowerShell，将 Zig 0.14.1 加入 PATH。下列命令编译 HighDPI 示例并显示其文件摘要。

```powershell
zig cc -target x86-windows-gnu -shared -O2 -s high_dpi.c -o HighDPI.plugin.dll -luser32
(Get-FileHash -Algorithm SHA256 .\HighDPI.plugin.dll).Hash.ToLowerInvariant()
```

新插件请同时修改源码中的 ID、清单和 DLL 文件名。把含清单和 DLL 的文件夹交给管理器选项 3。更新使用同一个 ID 和新的文件摘要，停用状态会被保留。

## 命令行

在宿主解压目录（能看到 FVP-Plugin-Host.cmd 的文件夹）的资源管理器地址栏输入 `cmd`，按回车。将以下路径改为自己的游戏路径，每行是一条命令。先选 install 或 host-only，前者会同时安装回跳，后者只装宿主。

```bat
FVP-Plugin-Host.cmd install "D:\Games\Memoria"
FVP-Plugin-Host.cmd add "D:\Games\Memoria" "plugins\HighDPI"
FVP-Plugin-Host.cmd list "D:\Games\Memoria"
FVP-Plugin-Host.cmd disable "D:\Games\Memoria" HighDPI
FVP-Plugin-Host.cmd enable "D:\Games\Memoria" HighDPI
FVP-Plugin-Host.cmd check "D:\Games\Memoria"
FVP-Plugin-Host.cmd describe "D:\Games\Memoria" "rewind.json"
FVP-Plugin-Host.cmd remove "D:\Games\Memoria" HighDPI
```

`describe` 在 Text-Jump 已启用且普通脚本通过核验时按第三版回跳规范导出 JSON，拒绝覆盖。只用于维护与交叉验证，正常启动无须运行。卸载整个宿主的命令为 `FVP-Plugin-Host.cmd uninstall "D:\Games\Memoria"`。
