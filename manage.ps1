param(
    [ValidateSet('Menu','Status','Install','InstallDirect','Uninstall','Analyze','Launch')][string]$Action = 'Menu',
    [string]$GameDir,
    [string]$PythonPath,
    [string]$TranslationPack
)

$ErrorActionPreference = 'Stop'
Import-Module Microsoft.PowerShell.Utility
$root = Split-Path -Parent $PSScriptRoot
$builtInProfiles = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'profiles.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$autoProfiles = Join-Path $PSScriptRoot '识别记录'
$directConfig = Join-Path $PSScriptRoot 'direct-hd.json'
$embeddedHdIndex = Join-Path $PSScriptRoot 'embedded-hd\index.json'

function Get-Profiles {
    $builtInProfiles
    if (Test-Path -LiteralPath $autoProfiles -PathType Container) {
        foreach ($file in Get-ChildItem -LiteralPath $autoProfiles -Filter '*.json' -File) {
            Get-Content -LiteralPath $file.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
        }
    }
}

function Test-PythonRuntime($Runtime) {
    $arguments = @($Runtime.Args) + @('-I', '-c', 'import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)')
    try {
        & $Runtime.Exe @arguments *> $null
        return $LASTEXITCODE -eq 0
    } catch {
        return $false
    }
}

function Find-Python {
    if ($PythonPath) {
        $runtime = [PSCustomObject]@{Exe=$PythonPath; Args=@()}
        if (Test-PythonRuntime $runtime) { return $runtime }
        throw '-PythonPath 指定的解释器无法运行，或版本低于 Python 3.9。'
    }

    $commands = Get-Command python.exe, python3.exe, py.exe -CommandType Application -All -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notmatch '\\Microsoft\\WindowsApps\\python3?\.exe$' }
    foreach ($command in $commands) {
        $runtime = [PSCustomObject]@{Exe=$command.Source; Args=@()}
        if ($command.Name -eq 'py.exe') { $runtime.Args = @('-3') }
        if (Test-PythonRuntime $runtime) { return $runtime }
    }

    throw '自动识别需要 Python 3.9 或更新版本。请安装 Python 并加入 PATH，或通过 -PythonPath 指定解释器。'
}

function Register-AutomaticProfile([string]$Directory) {
    $target = (Resolve-Path -LiteralPath $Directory).Path
    $runtime = Find-Python
    $arguments = @($runtime.Args) + @((Join-Path $PSScriptRoot 'auto.py'), $target)
    $ErrorActionPreference = 'Continue'
    $output = & $runtime.Exe @arguments 2>&1
    if ($LASTEXITCODE -ne 0) {
        $detail = ($output | ForEach-Object { $_.ToString() }) -join ' '
        throw "未识别到可自动安装的 FVP 脚本。$detail"
    }
    $ErrorActionPreference = 'Stop'
    $profile = ($output -join [Environment]::NewLine) | ConvertFrom-Json
    $script = Join-Path $target $profile.script
    if ($profile.original -notmatch '^[0-9a-f]{64}$' -or (Get-Digest $script) -ne $profile.original) {
        throw '识别后的脚本校验失败。'
    }
    [IO.Directory]::CreateDirectory($autoProfiles) | Out-Null
    $path = Join-Path $autoProfiles ($profile.original + '.json')
    $directories = @($target)
    if (Test-Path -LiteralPath $path -PathType Leaf) {
        $old = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
        $directories = @($directories + @($old.directories) | Where-Object { $_ } | Select-Object -Unique)
    }
    $profile | Add-Member -NotePropertyName directories -NotePropertyValue $directories
    [IO.File]::WriteAllText($path, (($profile | ConvertTo-Json -Depth 8) + [Environment]::NewLine))
    Write-Host '已识别脚本。可在列表选择安装。'
}

function Get-Digest([string]$Path) {
    (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

function Read-DirectRecord([string]$Directory) {
    $record = Join-Path $Directory '.fvp-jump-direct\state.json'
    if (Test-Path -LiteralPath $record -PathType Leaf) {
        Get-Content -LiteralPath $record -Raw -Encoding UTF8 | ConvertFrom-Json
    }
}

function ConvertFrom-Hex([string]$Hex) {
    $bytes = New-Object byte[] ($Hex.Length / 2)
    for ($i = 0; $i -lt $bytes.Length; $i++) {
        $bytes[$i] = [Convert]::ToByte($Hex.Substring($i * 2, 2), 16)
    }
    return ,$bytes
}

function Read-LoaderTarget([string]$Config) {
    $bytes = [IO.File]::ReadAllBytes($Config)
    if ($bytes.Length -lt 20 -or [Text.Encoding]::ASCII.GetString($bytes, 0, 16) -cne 'STmoeSTmoechu>_<') {
        return
    }
    $length = [BitConverter]::ToUInt32($bytes, 16)
    if ($length -gt [Math]::Floor(($bytes.Length - 20) / 2)) { return }
    [Text.Encoding]::Unicode.GetString($bytes, 20, 2 * $length).TrimEnd([char]0)
}

function Confirm-AstralLoader([string]$Directory, [string]$Target) {
    $cache = Join-Path $Directory 'FVPLOG.ini'
    if (!(Test-Path -LiteralPath $cache -PathType Leaf)) { throw '缺少白永汉化启动配置。请用 T 直接安装。' }
    $cached = Read-LoaderTarget $cache
    $expected = Join-Path $Directory $Target
    if ($cached -ne $expected) { throw 'FVPLoader 配置未指向当前目录的中文启动程序。请卸载后在当前目录重新安装。' }
    $data = [IO.File]::ReadAllBytes($cache)
    $length = [BitConverter]::ToUInt32($data, 16)
    if ($data.Length -ne (23 + 2 * $length) -or $data[-1] -ne 1) {
        throw 'FVPLoader 的字体设置未启用。请检查汉化启动配置。'
    }
}

function Resolve-LaunchDirectory([string]$Directory, $Profile) {
    # The legacy FVPLoader cache can point to the executable of a moved copy.
    $config = Join-Path $Directory 'FVPLOG.ini'
    if ($Profile.launcher -ne '_StartGameZH.bat' -or !(Test-Path -LiteralPath $config -PathType Leaf)) {
        return $Directory
    }
    $exe = Read-LoaderTarget $config
    if ($exe -notmatch '^[A-Za-z]:\\' -or [IO.Path]::GetFileName($exe) -ne ($Profile.exe + '.exe')) {
        return $Directory
    }
    if (!(Test-Path -LiteralPath $exe -PathType Leaf)) { return $Directory }
    $parent = Split-Path -Parent (Resolve-Path -LiteralPath $exe).Path
    if (Test-Path -LiteralPath (Join-Path $parent $Profile.script) -PathType Leaf) { return $parent }
    return $Directory
}

function Get-Entries([string[]]$Directories) {
    $seen = @{}
    $hashes = @{}
    $profiles = @(Get-Profiles)
    foreach ($directory in $Directories) {
        $location = (Resolve-Path -LiteralPath $directory).Path
        $record = Read-DirectRecord $location
        foreach ($profile in $profiles) {
            if ($record -and $record.script -ne $profile.script) { continue }
            if ($record -and $record.original -and $record.original -ne $profile.original) { continue }
            if ($record -and $record.script -eq $profile.script) { $target = $location }
            else {
                if (!(Test-Path -LiteralPath (Join-Path $location $profile.script) -PathType Leaf)) { continue }
                $target = Resolve-LaunchDirectory $location $profile
            }
            $script = Join-Path $target $profile.script
            if (!$hashes.ContainsKey($script)) {
                try { $hashes[$script] = Get-Digest $script }
                catch { $hashes[$script] = $null }
            }
            $entry = [PSCustomObject]@{
                Profile = $profile
                Directory = $target
                Script = $script
            }
            if (!$seen.ContainsKey($script) -or
                ((Get-State $seen[$script] $hashes[$script]) -eq '版本不匹配' -and
                 (Get-State $entry $hashes[$script]) -ne '版本不匹配')) {
                $seen[$script] = $entry
            }
        }
    }
    $seen.Values | Sort-Object Directory,Script
}

function Get-State($Entry, [string]$Hash) {
    if (!$Hash) { return '脚本缺失' }
    if ($Hash -eq $Entry.Profile.patched) { return '已安装 · 64' }
    if ($Hash -eq $Entry.Profile.original) { return '可安装' }
    if (@($Entry.Profile.previous) -contains $Hash) { return '可更新 · 64' }
    return '版本不匹配'
}

function Start-PatchedGame($Entry) {
    $profile = $Entry.Profile
    $directory = $Entry.Directory
    $lock = [IO.FileStream]::new(($Entry.Script + '.fvp-jump.lock'), 'OpenOrCreate', 'ReadWrite', 'None', 1, 'DeleteOnClose')
    try {
        $record = Read-DirectRecord $directory
        if ($record -and $record.phase -ne 'installed') { throw '直接安装尚未完成。请先卸载恢复。' }
        if ((Get-Digest $Entry.Script) -ne $profile.patched) {
            throw '当前 HCB 未通过回跳补丁校验。请先安装或更新补丁。'
        }
        if (Get-Process -Name @($profile.process_names) -ErrorAction SilentlyContinue) {
            throw '请先退出已运行的游戏和启动器。'
        }
        if ([IO.Path]::GetFileName($profile.launcher) -ne $profile.launcher) {
            throw '无法确认汉化启动入口。'
        }
        $launcher = Join-Path $directory $profile.launcher
        if (!(Test-Path -LiteralPath $launcher -PathType Leaf)) { throw '找不到原汉化启动入口。' }
        if ($profile.launcher -ne '_StartGameZH.bat') {
            if ([IO.Path]::GetExtension($launcher) -ne '.exe') { throw '无法确认汉化启动入口。' }
            if ($profile.local_sprites -or $profile.ui_port) {
                if ($profile.ui_port -and $directory -match '[^\x00-\x7F]') { throw '此汉化启动器需要全英文游戏路径。' }
                foreach ($file in $profile.launch_hashes.PSObject.Properties) {
                    $target = Join-Path $directory $file.Name
                    if (!(Test-Path -LiteralPath $target -PathType Leaf) -or (Get-Digest $target) -ne $file.Value) {
                        throw "汉化启动文件校验失败。$($file.Name)"
                    }
                }
                $extension = [IO.Path]::GetExtension($profile.script)
                $scripts = @(Get-ChildItem -LiteralPath $directory -File -Force -Filter ('*' + $extension))
                if ($scripts.Count -ne 1 -or $scripts[0].FullName -ne $Entry.Script) {
                    throw '存在多个汉化脚本或找不到已校验的脚本，无法确认启动目标。'
                }
                if ($profile.local_sprites -and !(Test-Path -LiteralPath (Join-Path $directory 'graph_bs') -PathType Container)) {
                    throw '缺少汉化所需的 graph_bs 立绘目录。请检查安装。'
                }
                if ($profile.loader_target) { Confirm-AstralLoader $directory $profile.loader_target }
            }
            Start-Process -FilePath $launcher -WorkingDirectory $directory
            return
        }

        if ($profile.exe -notmatch '^[\w.-]+$') { throw '无法确认 FVPLoader 的游戏程序。' }
        $name = $profile.exe + '.exe'
        $exe = Join-Path $directory $name
        $loader = Join-Path $directory 'FVPLoaderGui.exe'
        $kernel = Join-Path $directory 'FVPKernel.dll'
        if ($record) {
            foreach ($file in @($launcher, $exe, $loader, $kernel)) {
                $expectedHash = $record.launch_files.([IO.Path]::GetFileName($file))
                if ($expectedHash -notmatch '^[0-9a-f]{64}$' -or (Get-Digest $file) -ne $expectedHash) {
                    throw '直接安装的汉化启动文件已变化，请检查安装。'
                }
            }
        }
        $commands = @(Get-Content -LiteralPath $launcher | ForEach-Object { $_.Trim() } |
                      Where-Object { $_ -and $_ -notmatch '^@?echo\s+off$' })
        $expected = '^(?:"FVPLoaderGui\.exe"|FVPLoaderGui\.exe)\s+(?:"{0}"|{0})$' -f [regex]::Escape($name)
        if ($commands.Count -ne 1 -or $commands[0] -notmatch $expected -or
            @($exe, $loader, $kernel | Where-Object { !(Test-Path -LiteralPath $_ -PathType Leaf) }).Count) {
            throw '无法确认 _StartGameZH.bat 的启动目标。'
        }
        $overlays = @(@($profile.exe, ($profile.exe -replace '_HD$', '')) | Select-Object -Unique |
                      ForEach-Object { Join-Path $directory ('.' + $_ + '.hcb') } |
                      Where-Object { Test-Path -LiteralPath $_ -PathType Leaf })
        if ($overlays.Count -ne 1 -or $overlays[0] -ne $Entry.Script) {
            throw '存在多个汉化 HCB，或无法确认 FVPLoader 会加载已校验的 HCB。'
        }
        $config = Join-Path $directory 'FVPLOG.ini'
        if (Test-Path -LiteralPath $config) {
            $cached = Read-LoaderTarget $config
            if ($cached -notmatch '^[A-Za-z]:\\' -or [IO.Path]::GetFullPath($cached) -ne [IO.Path]::GetFullPath($exe)) {
                throw 'FVPLoader 的缓存未指向当前目录。请用原汉化入口重新定位游戏后重试。'
            }
        }
        Start-Process -FilePath $loader -ArgumentList $name -WorkingDirectory $directory
    } finally {
        $lock.Dispose()
    }
}

function Show-Entries($Entries) {
    for ($i = 0; $i -lt $Entries.Count; $i++) {
        $entry = $Entries[$i]
        try { $state = Get-State $entry (Get-Digest $entry.Script) }
        catch { $state = '无法读取脚本' }
        Write-Host ("{0}. {1}  [{2}]" -f ($i + 1), $entry.Profile.title, $state)
        Write-Host ("   " + $entry.Directory)
    }
}

function Confirm-Slots($Entry, [int]$First) {
    $profile = $Entry.Profile
    if ($First -gt $profile.slots[1]) { return }
    $directories = @((Join-Path $Entry.Directory 'save'))
    if ($profile.project) {
        $favorite = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'FAVORITE'
        $directories += Join-Path (Join-Path $favorite $profile.project) 'save'
    }
    foreach ($dir in $directories) {
        foreach ($n in $First..$profile.slots[1]) {
            $file = Join-Path $dir ('s{0:000}.bin' -f $n)
            if (Test-Path -LiteralPath $file) { throw "回跳专用槽已有文件，已停止安装。$file" }
        }
    }
}

function Invoke-DirectAction([string]$Operation, [string]$Directory, [string]$Archive) {
    if (!(Test-Path -LiteralPath $directConfig -PathType Leaf)) { throw '请用统一管理器操作直接安装。' }
    $location = (Resolve-Path -LiteralPath $Directory).Path
    $config = Get-Content -LiteralPath $directConfig -Raw -Encoding UTF8 | ConvertFrom-Json
    $record = Read-DirectRecord $location
    if ($Operation -eq 'restore') {
        if (!$record) { throw '找不到直接安装的备份记录。' }
        $spec = @($config.games | Where-Object { $_.script -eq $record.script })
    } else {
        if ($record) { throw '这个目录已直接安装。请先卸载再更换。' }
        $bundle = $null
        if (!$Archive -and (Test-Path -LiteralPath $embeddedHdIndex -PathType Leaf)) {
            $bundle = Get-Content -LiteralPath $embeddedHdIndex -Raw -Encoding UTF8 | ConvertFrom-Json
        }
        $spec = @($config.games | Where-Object {
            $native = Join-Path $location $_.native
            (($bundle -and $bundle.games.($_.script)) -or ($Archive -and !$_.embedded_only)) -and
                (Test-Path -LiteralPath $native -PathType Leaf) -and
                (!$_.native_sha256 -or (Get-Digest $native) -eq $_.native_sha256)
        })
    }
    if ($spec.Count -ne 1) { throw '无法确认目标 HD 游戏或底版。请选择对应的游戏目录。' }
    $sourceHash = if ($record -and $record.original) { $record.original } else { $spec[0].translation_sha256 }
    if ($Operation -eq 'install' -and !$Archive) {
        if (!(Test-Path -LiteralPath $embeddedHdIndex -PathType Leaf)) { throw '请提供汉化 2.2 原始压缩包。' }
        $sourceHash = $bundle.games.($spec[0].script).original
    }
    $profile = $builtInProfiles | Where-Object { $_.script -eq $spec[0].script -and $_.original -eq $sourceHash } |
        Select-Object -First 1
    if (!$profile) { throw '缺少对应的直接安装配置。' }
    if ($Operation -eq 'install' -and $profile.ui_port -and $location -match '[^\x00-\x7F]') {
        throw '此汉化启动器需要全英文游戏路径。'
    }
    $script = Join-Path $location $profile.script
    $lock = [IO.FileStream]::new(($script + '.fvp-jump.lock'), 'OpenOrCreate', 'ReadWrite', 'None', 1, 'DeleteOnClose')
    try {
        if (Get-Process -Name @($profile.process_names) -ErrorAction SilentlyContinue) { throw '请退出游戏和启动器。' }
        if ($Operation -eq 'install' -and (!(Test-Path -LiteralPath $script -PathType Leaf) -or
                                          (Get-Digest $script) -ne $profile.patched)) {
            Confirm-Slots ([PSCustomObject]@{Directory=$location; Profile=$profile}) ([int]$profile.slots[0])
        }
        $runtime = Find-Python
        $arguments = @($runtime.Args) + @((Join-Path $PSScriptRoot 'direct.py'), $Operation, $location, $profile.script)
        if ($Operation -eq 'install' -and $Archive) { $arguments += (Resolve-Path -LiteralPath $Archive).Path }
        $ErrorActionPreference = 'Continue'
        $output = & $runtime.Exe @arguments 2>&1
        if ($LASTEXITCODE -ne 0) { throw ($output -join [Environment]::NewLine) }
        if ($Operation -eq 'install') { Write-Host '直接安装完成。按 L 校验并启动。' }
        else { Write-Host '直接安装已卸载，文件已恢复到安装前。' }
    } finally {
        $lock.Dispose()
    }
}

function Write-PatchedScript([string]$Source, [string]$Destination, $Profile) {
    $bytes = [IO.File]::ReadAllBytes($Source)
    $extra = ConvertFrom-Hex $Profile.extra
    $boundary = $bytes.Length
    if ($null -ne $Profile.boundary) { $boundary = [int]$Profile.boundary }
    $result = New-Object byte[] ($bytes.Length + $extra.Length)
    [Buffer]::BlockCopy($bytes, 0, $result, 0, $boundary)
    [Buffer]::BlockCopy($extra, 0, $result, $boundary, $extra.Length)
    [Buffer]::BlockCopy($bytes, $boundary, $result, $boundary + $extra.Length, $bytes.Length - $boundary)
    foreach ($edit in $Profile.edits) {
        $part = ConvertFrom-Hex $edit[1]
        [Buffer]::BlockCopy($part, 0, $result, [int]$edit[0], $part.Length)
    }
    [IO.File]::WriteAllBytes($Destination, $result)
}

function Set-Patch($Entry, [string]$Operation) {
    $profile = $Entry.Profile
    $record = Read-DirectRecord $Entry.Directory
    if ($record) {
        if ($Operation -eq 'Uninstall') {
            Invoke-DirectAction 'restore' $Entry.Directory
            return $true
        }
        if ($record.phase -ne 'installed') { throw '直接安装尚未完成。请先卸载恢复。' }
        Write-Host "$($profile.title) · 已直接安装。更换模式前请先卸载。"
        return $false
    }
    $backup = $Entry.Script + '.fvp-jump.original'
    $legacy = Join-Path (Join-Path $Entry.Directory '文本跳转补丁') $profile.legacy_backup
    $lock = $null
    $staging = $null
    $backupStage = $null
    try {
        $lock = [IO.FileStream]::new(($Entry.Script + '.fvp-jump.lock'), 'OpenOrCreate', 'ReadWrite', 'None', 1, 'DeleteOnClose')
        if (Read-DirectRecord $Entry.Directory) { throw '安装状态已变化。请重新选择操作。' }
        $hash = Get-Digest $Entry.Script
        $state = Get-State $Entry $hash
        if ($state -eq '版本不匹配') { throw '当前脚本的 SHA-256 与已验证版本不匹配。' }
        if (($Operation -eq 'Install' -and $hash -eq $profile.patched) -or
            ($Operation -eq 'Uninstall' -and $hash -eq $profile.original)) {
            Write-Host "$($profile.title) · $state"
            return $false
        }
        if (Get-Process -Name @($profile.process_names) -ErrorAction SilentlyContinue) {
            throw '请退出游戏和启动器后重试。'
        }

        $variantBackup = $backup + '.' + $profile.original
        if ((Test-Path -LiteralPath $variantBackup -PathType Leaf) -or
            ((Test-Path -LiteralPath $backup -PathType Leaf) -and (Get-Digest $backup) -ne $profile.original)) {
            $backup = $variantBackup
        }
        $hasBackup = Test-Path -LiteralPath $backup -PathType Leaf
        $hasLegacy = (Test-Path -LiteralPath $legacy -PathType Leaf) -and (Get-Digest $legacy) -eq $profile.original
        $source = $Entry.Script
        if ($hasBackup) { $source = $backup }
        elseif ($hasLegacy) { $source = $legacy }
        if ((Get-Digest $source) -ne $profile.original) { throw '缺少可用的原版脚本备份。' }

        $nonce = [guid]::NewGuid().ToString('N')
        $staging = Join-Path $Entry.Directory ('.fvp-jump-' + $nonce + '.tmp')
        $rollback = Join-Path $Entry.Directory ('.fvp-jump-' + $nonce + '.previous')
        $backupFromSwap = $false
        if ($Operation -eq 'Install') {
            if (!$hasBackup) {
                $first = [int]$profile.slots[0]
                if ($hasLegacy) { $first = [int]$profile.legacy_last_slot + 1 }
                Confirm-Slots $Entry $first
                if ($hash -eq $profile.original) { $backupFromSwap = $true }
                else {
                    $backupStage = $backup + '.' + $nonce + '.tmp'
                    [IO.File]::Copy($source, $backupStage, $false)
                    if ((Get-Digest $backupStage) -ne $profile.original) { throw '备份校验失败。' }
                    [IO.File]::Move($backupStage, $backup)
                }
            }
            Write-PatchedScript $source $staging $profile
            $expected = $profile.patched
        } else {
            [IO.File]::Copy($source, $staging, $false)
            $expected = $profile.original
        }
        if ((Get-Digest $staging) -ne $expected -or (Get-Digest $Entry.Script) -ne $hash) {
            throw '写入前校验失败。'
        }
        $preserve = if ($backupFromSwap) { $backup } else { $rollback }
        [IO.File]::Replace($staging, $Entry.Script, $preserve)
        if ((Get-Digest $Entry.Script) -ne $expected) { throw "写入校验失败。请保留 $preserve" }
        if (!$backupFromSwap) { [IO.File]::Delete($rollback) }
        $message = if ($Operation -eq 'Install') { '安装完成，最多 64 个回跳点。' } else { '卸载完成，已恢复原脚本。' }
        Write-Host "$($profile.title) · $message"
        return $true
    } finally {
        if ($staging) { [IO.File]::Delete($staging) }
        if ($backupStage) { [IO.File]::Delete($backupStage) }
        if ($lock) { $lock.Dispose() }
    }
}

function Invoke-Entries($Entries, [string]$Operation) {
    $changed = 0
    $unchanged = 0
    $failed = 0
    foreach ($entry in $Entries) {
        try {
            if (Set-Patch $entry $Operation) { $changed++ }
            else { $unchanged++ }
        }
        catch {
            $failed++
            Write-Host "$($entry.Profile.title) · $($entry.Directory) · $($_.Exception.Message)" -ForegroundColor Red
        }
    }
    if ($Entries.Count -gt 1) {
        Write-Host "批量结果 · 完成 $changed 项，已是目标状态 $unchanged 项，失败 $failed 项。"
    }
    return ($failed -eq 0)
}

function Select-Entries($Entries) {
    if (!$Entries.Count) { Write-Host '列表中没有游戏。'; return }
    $selection = (Read-Host '游戏序号（例如 1,3，输入 * 选择全部，直接回车返回）').Trim()
    if (!$selection) { return }
    if ($selection -in '*','全部') { return $Entries }

    $seen = [System.Collections.Generic.HashSet[int]]::new()
    $selected = [System.Collections.Generic.List[object]]::new()
    foreach ($token in ($selection -split '[,，、\s]+')) {
        $index = 0
        if (![int]::TryParse($token, [ref]$index) -or $index -lt 1 -or $index -gt $Entries.Count) {
            Write-Host "无效的游戏序号「$token」。请重新选择。"
            return
        }
        if ($seen.Add($index)) { $selected.Add($Entries[$index - 1]) }
    }
    return $selected.ToArray()
}

function Find-Games {
    $remembered = @(Get-Profiles | ForEach-Object { $_.directories } | Where-Object {
        $_ -and (Test-Path -LiteralPath $_ -PathType Container)
    })
    @(Get-Entries (@($root) + @(Get-ChildItem -LiteralPath $root -Directory |
                              Select-Object -ExpandProperty FullName) + $remembered))
}

if ($Action -eq 'Analyze') {
    if (!$GameDir) { Write-Host '请指定游戏目录。'; exit 1 }
    try { Register-AutomaticProfile $GameDir.Trim('"'); exit 0 }
    catch { Write-Host $_.Exception.Message -ForegroundColor Red; exit 1 }
}

if ($Action -eq 'InstallDirect') {
    if (!$GameDir) { Write-Host '请指定游戏目录。'; exit 1 }
    try { Invoke-DirectAction 'install' $GameDir.Trim('"') $TranslationPack.Trim('"'); exit 0 }
    catch { Write-Host $_.Exception.Message -ForegroundColor Red; exit 1 }
}

if ($Action -ne 'Menu') {
    if ($Action -eq 'Launch' -and !$GameDir) { Write-Host '请指定要启动的游戏目录。'; exit 1 }
    $entries = if ($GameDir) { @(Get-Entries @($GameDir.Trim('"'))) } else { @(Find-Games) }
    $entries = @($entries)
    if (!$entries.Count) { Write-Host '这个目录没有已支持的 FVP 脚本。'; exit 1 }
    if ($Action -eq 'Status') { Show-Entries $entries; exit 0 }
    if ($Action -eq 'Launch') {
        try {
            if ($entries.Count -ne 1) { throw '请在管理器中选择一个游戏启动。' }
            if ($entries[0].Directory -ne (Resolve-Path -LiteralPath $GameDir.Trim('"')).Path) {
                throw 'FVPLoader 的缓存指向另一份游戏。请选择实际的游戏目录。'
            }
            Start-PatchedGame $entries[0]
            exit 0
        } catch { Write-Host $_.Exception.Message -ForegroundColor Red; exit 1 }
    }
    if (Invoke-Entries $entries $Action) { exit 0 } else { exit 1 }
}

$extraDirectories = @()
if ($GameDir) { $extraDirectories += $GameDir.Trim('"') }
$version = (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'VERSION') -Raw -Encoding ASCII).Trim()
while ($true) {
    $discovered = @(Find-Games)
    $entries = @(Get-Entries (@($discovered | Select-Object -ExpandProperty Directory) + $extraDirectories))
    Write-Host ''
    Write-Host "FVP 文本回跳补丁 $version · 64"
    Show-Entries $entries
    Write-Host ''
    Write-Host 'A  批量增量安装   I  增量安装   U  卸载   D  添加或识别游戏   L  校验并启动   Q  退出'
    if (Test-Path -LiteralPath $directConfig -PathType Leaf) {
        if (Test-Path -LiteralPath $embeddedHdIndex -PathType Leaf) { Write-Host 'T  直接安装（使用内置 HD 汉化）' }
        else { Write-Host 'T  直接安装（导入 HD 游戏的汉化 2.2 原包）' }
    }
    switch ((Read-Host '选择操作').Trim().ToUpperInvariant()) {
        'A' { if ($entries.Count) { $null = Invoke-Entries $entries 'Install' } }
        'D' {
            $folder = (Read-Host '游戏目录').Trim('"')
            if (!(Test-Path -LiteralPath $folder -PathType Container)) {
                Write-Host '没有找到该游戏目录。'
                continue
            }
            try {
                $known = @(Get-Entries @($folder) | Where-Object {
                    (Get-State $_ (Get-Digest $_.Script)) -ne '版本不匹配'
                })
                if (!$known.Count) {
                    Write-Host '正在检查 HCB 字节码和汉化路径。'
                    Register-AutomaticProfile $folder
                }
                $extraDirectories += $folder
            } catch { Write-Host $_.Exception.Message -ForegroundColor Red }
        }
        'Q' { exit 0 }
        'T' {
            $folder = (Read-Host '要直接安装的游戏目录').Trim('"')
            if (!$folder) { continue }
            $archive = ''
            if (!(Test-Path -LiteralPath $embeddedHdIndex -PathType Leaf)) {
                $archive = (Read-Host '汉化 2.2 原始 .7z 压缩包路径').Trim('"')
                if (!$archive) { continue }
            }
            try {
                Invoke-DirectAction 'install' $folder $archive
                $extraDirectories += (Resolve-Path -LiteralPath $folder).Path
            } catch { Write-Host $_.Exception.Message -ForegroundColor Red }
        }
        'L' {
            $selected = @(Select-Entries $entries)
            if ($selected.Count -eq 1) {
                try { Start-PatchedGame $selected[0] }
                catch { Write-Host $_.Exception.Message -ForegroundColor Red }
            } elseif ($selected.Count -gt 1) { Write-Host '每次请选择一个游戏启动。' }
        }
        { $_ -in 'I','U' } {
            $operation = if ($_ -eq 'I') { 'Install' } else { 'Uninstall' }
            $selected = @(Select-Entries $entries)
            if ($selected.Count) { $null = Invoke-Entries $selected $operation }
        }
        default { Write-Host '请选择列表里的操作。' }
    }
}
