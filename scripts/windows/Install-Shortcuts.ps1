[CmdletBinding()]
param([string]$Destination)
$ErrorActionPreference = 'Stop'
$projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
$entry = Join-Path $PSScriptRoot 'HikingGIS.ps1'
$shellPath = Join-Path $env:SystemRoot 'System32/WindowsPowerShell/v1.0/powershell.exe'
$wsh = New-Object -ComObject WScript.Shell
if (-not $PSBoundParameters.ContainsKey('Destination')) {
    $Destination = [Environment]::GetFolderPath('DesktopDirectory')
    if (-not $Destination) { $Destination = $wsh.SpecialFolders.Item('Desktop') }
}
if (-not $Destination -or -not (Test-Path -LiteralPath $Destination -PathType Container)) {
    throw '无法确认桌面目录。请在核实路径后用 -Destination 显式指定现有目录。'
}
if (-not (Test-Path -LiteralPath $entry -PathType Leaf) -or
    -not (Test-Path -LiteralPath $shellPath -PathType Leaf)) {
    throw '找不到项目入口或 Windows PowerShell。'
}
$Destination = (Resolve-Path -LiteralPath $Destination).ProviderPath
$items = @(
    @{ Name = 'HikingGIS'; Action = 'start'; Description = '检查并启动 HikingGIS 前后端，准备好后打开浏览器' },
    @{ Name = '停止 HikingGIS'; Action = 'stop'; Description = '只停止 HikingGIS 启动器创建的服务进程' }
)
function Test-ProjectShortcut($path, $arguments) {
    $shortcut = $wsh.CreateShortcut($path)
    return ($shortcut.TargetPath -eq $shellPath -and
        $shortcut.Arguments -ceq $arguments -and
        $shortcut.WorkingDirectory -eq $projectRoot -and
        $shortcut.WindowStyle -eq 1)
}

function Get-LinkHash($path) {
    if (Test-Path -LiteralPath $path) {
        return (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash
    }
    return $null
}

foreach ($item in $items) {
    $item.Path = Join-Path $Destination ($item.Name + '.lnk')
    # Process-only execution policy. Match the exact entry, including its action.
    $item.Arguments = '-NoLogo -NoProfile -ExecutionPolicy Bypass -File "' + $entry + '" -Action ' + $item.Action
    $item.Before = Get-LinkHash $item.Path
    if ($item.Before -and -not (Test-ProjectShortcut $item.Path $item.Arguments)) {
        throw "已有同名快捷方式的归属或属性待确认：$($item.Path)"
    }
}

$missing = @($items | Where-Object { -not $_.Before })
if ($missing.Count -eq 0) {
    $items | ForEach-Object { Write-Output $_.Path }
    return
}

$stage = Join-Path $Destination ('.hikinggis-' + [guid]::NewGuid().ToString('N'))
$written = @()
try {
    [void](New-Item -Path $stage -ItemType Directory)
    foreach ($item in $missing) {
        $item.Stage = Join-Path $stage ($item.Name + '.lnk')
        $shortcut = $wsh.CreateShortcut($item.Stage)
        $shortcut.TargetPath = $shellPath
        $shortcut.Arguments = $item.Arguments
        $shortcut.WorkingDirectory = $projectRoot
        $shortcut.Description = $item.Description
        $shortcut.WindowStyle = 1
        $shortcut.IconLocation = "$shellPath,0"
        $shortcut.Save()
        if (-not (Test-ProjectShortcut $item.Stage $item.Arguments)) {
            throw "临时快捷方式属性回读失败：$($item.Name)"
        }
        $item.After = Get-LinkHash $item.Stage
    }
    foreach ($item in $missing) {
        # File.Move refuses an existing destination, including one created after preflight.
        [IO.File]::Move($item.Stage, $item.Path)
        $written += $item
        if (-not (Test-ProjectShortcut $item.Path $item.Arguments)) {
            throw "已写入的快捷方式属性回读失败：$($item.Name)"
        }
    }
    $items | ForEach-Object { Write-Output $_.Path }
} catch {
    for ($i = $written.Count - 1; $i -ge 0; $i--) {
        $item = $written[$i]
        try {
            if ((Get-LinkHash $item.Path) -ne $item.After) {
                throw "目标已变化：$($item.Path)"
            }
            [IO.File]::Delete($item.Path)
        } catch {
            Write-Warning "撤销本次新建链接失败：$($item.Path)。$($_.Exception.Message)"
        }
    }
    throw
} finally {
    if (Test-Path -LiteralPath $stage -PathType Container) {
        foreach ($item in $missing) {
            if ($item.Stage) { [IO.File]::Delete($item.Stage) }
        }
        [IO.Directory]::Delete($stage)
    }
}
