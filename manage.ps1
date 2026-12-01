param(
    [ValidateSet('Menu','Status','Install','Uninstall','Analyze')][string]$Action = 'Menu',
    [string]$GameDir,
    [string]$PythonPath
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$builtInProfiles = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'profiles.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$autoProfiles = Join-Path $PSScriptRoot '识别记录'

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
        throw "未识别到可自动安装的 FVP HD 脚本。$detail"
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

function ConvertFrom-Hex([string]$Hex) {
    $bytes = New-Object byte[] ($Hex.Length / 2)
    for ($i = 0; $i -lt $bytes.Length; $i++) {
        $bytes[$i] = [Convert]::ToByte($Hex.Substring($i * 2, 2), 16)
    }
    return ,$bytes
}

function Resolve-LaunchDirectory([string]$Directory, $Profile) {
    # The legacy FVPLoader cache can point to the executable of a moved copy.
    $config = Join-Path $Directory 'FVPLOG.ini'
    if ($Profile.launcher -ne '_StartGameZH.bat' -or !(Test-Path -LiteralPath $config -PathType Leaf)) {
        return $Directory
    }
    $bytes = [IO.File]::ReadAllBytes($config)
    if ($bytes.Length -lt 20 -or [Text.Encoding]::ASCII.GetString($bytes, 0, 16) -cne 'STmoeSTmoechu>_<') {
        return $Directory
    }
    $length = [BitConverter]::ToUInt32($bytes, 16)
    if ($length -gt [Math]::Floor(($bytes.Length - 20) / 2)) { return $Directory }
    $exe = [Text.Encoding]::Unicode.GetString($bytes, 20, 2 * $length).TrimEnd([char]0)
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
        foreach ($profile in $profiles) {
            if (!(Test-Path -LiteralPath (Join-Path $location $profile.script) -PathType Leaf)) { continue }
            $target = Resolve-LaunchDirectory $location $profile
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
    if ($Hash -eq $Entry.Profile.patched) { return '已安装 · 64' }
    if ($Hash -eq $Entry.Profile.original) { return '可安装' }
    if (@($Entry.Profile.previous) -contains $Hash) { return '可更新 · 64' }
    return '版本不匹配'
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
    $backup = $Entry.Script + '.fvp-jump.original'
    $legacy = Join-Path (Join-Path $Entry.Directory '文本跳转补丁') $profile.legacy_backup
    $lock = $null
    $staging = $null
    $backupStage = $null
    try {
        $lock = [IO.FileStream]::new(($Entry.Script + '.fvp-jump.lock'), 'OpenOrCreate', 'ReadWrite', 'None', 1, 'DeleteOnClose')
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

        $hasBackup = Test-Path -LiteralPath $backup -PathType Leaf
        $hasLegacy = Test-Path -LiteralPath $legacy -PathType Leaf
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

if ($Action -ne 'Menu') {
    $entries = if ($GameDir) { @(Get-Entries @($GameDir.Trim('"'))) } else { @(Find-Games) }
    $entries = @($entries)
    if (!$entries.Count) { Write-Host '这个目录没有已支持的 FVP 脚本。'; exit 1 }
    if ($Action -eq 'Status') { Show-Entries $entries; exit 0 }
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
    Write-Host 'A  安装或升级全部   I  安装或升级（可多选）   U  卸载（可多选）   D  添加或识别游戏   Q  退出'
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
        { $_ -in 'I','U' } {
            $operation = if ($_ -eq 'I') { 'Install' } else { 'Uninstall' }
            $selected = @(Select-Entries $entries)
            if ($selected.Count) { $null = Invoke-Entries $selected $operation }
        }
        default { Write-Host '请选择列表里的操作。' }
    }
}
