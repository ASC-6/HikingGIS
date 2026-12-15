[CmdletBinding()]
param(
    [ValidateSet('start', 'stop', 'status')][string]$Action = 'start',
    [int]$FrontendPort = 5173,
    [int]$BackendPort = 8000,
    [switch]$NoBrowser,
    [switch]$Quiet,
    [string]$PythonExecutable
)
$ErrorActionPreference = 'Stop'
$env:Path = (Join-Path $PSScriptRoot '../../tools/node') + ';' + $env:Path
$env:PYTHONDONTWRITEBYTECODE = '1'
$actionLog = $null
$stage = 'entry'
$exitCode = 1
try {
    $projectRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
    if ($FrontendPort -lt 1024 -or $FrontendPort -gt 65535 -or
        $BackendPort -lt 1024 -or $BackendPort -gt 65535 -or $FrontendPort -eq $BackendPort) {
        throw '前后端端口应为两个不同的 1024–65535 端口。'
    }
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    $logDirectory = Join-Path $projectRoot "backend/storage/launcher/$FrontendPort-$BackendPort"
    try {
        [void][IO.Directory]::CreateDirectory($logDirectory)
        $actionId = [guid]::NewGuid().ToString('N')
        $actionLog = Join-Path $logDirectory "action-$Action-$actionId.log"
        $callerAtRoot = (Get-Location).ProviderPath -eq $projectRoot
        $sessionId = [Diagnostics.Process]::GetCurrentProcess().SessionId
        "utc=$([DateTime]::UtcNow.ToString('o')) action=$Action id=$actionId frontend=$FrontendPort backend=$BackendPort PowerShell=$($PSVersionTable.PSVersion) session=$sessionId caller_at_project_root=$callerAtRoot catalog=data/catalog/hikinggis.gpkg" |
            Set-Content -LiteralPath $actionLog -Encoding UTF8
    } catch {
        $actionLog = $null
        throw "启动器无法写入日志目录：$logDirectory"
    }
    $stage = 'python_discovery'
    $localPython = Join-Path $projectRoot '.venv/Scripts/python.exe'
    $windowsAppsAlias = '[\\/]Microsoft[\\/]WindowsApps[\\/]'
    [string]$pythonPath = ''
    $pythonSource = 'PATH'
    if ($PSBoundParameters.ContainsKey('PythonExecutable')) {
        $pythonPath = ([string]$PythonExecutable).Trim()
        $pythonSource = '-PythonExecutable'
    } elseif (Test-Path -LiteralPath $localPython) {
        $pythonPath = $localPython
        $pythonSource = '.venv'
    } else {
        foreach ($candidate in (Get-Command python.exe -CommandType Application -All -ErrorAction SilentlyContinue)) {
            if ($candidate.Path -notmatch $windowsAppsAlias -and
                (Test-Path -LiteralPath $candidate.Path -PathType Leaf)) {
                $pythonPath = $candidate.Path
                break
            }
        }
        if (-not $pythonPath) {
            throw 'Python 环境不可用：项目 .venv 和 PATH 中均未找到实际的 python.exe。可用 -PythonExecutable 指定现有解释器。'
        }
    }
    if ($pythonPath -notmatch '^(?:[A-Za-z]:[\\/]|\\\\)' -or $pythonPath -notmatch '\.exe$' -or
        $pythonPath -match $windowsAppsAlias -or -not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
        throw "$pythonSource 必须指向一个现有 Python .exe 的绝对文件路径。请检查路径和 WindowsApps 别名。"
    }
    $pythonPath = (Resolve-Path -LiteralPath $pythonPath).ProviderPath
    Add-Content -LiteralPath $actionLog -Value "python_source=$pythonSource python_path=$pythonPath" -Encoding UTF8
    $env:PYTHONIOENCODING = 'utf-8'
    $arguments = @((Join-Path $PSScriptRoot 'launcher.py'), $Action, '--frontend-port', [string]$FrontendPort, '--backend-port', [string]$BackendPort)
    if ($NoBrowser) { $arguments += '--no-browser' }
    $stage = 'python_probe'
    $version = & $pythonPath --version
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        $exitCode = $code
        throw "Python 版本检查失败（来源 $pythonSource，退出码 $code）。"
    }
    if ($version -isnot [string] -or $version -notmatch '^Python 3\.\d+(?:\.|$)') {
        throw "选中的程序未返回有效 Python 3 版本（来源 $pythonSource）。"
    }
    Add-Content -LiteralPath $actionLog -Value $version -Encoding UTF8
    Add-Content -LiteralPath $actionLog -Value "python_args=$(ConvertTo-Json -InputObject $arguments -Compress)" -Encoding UTF8
    $stage = 'launcher'
    & $pythonPath @arguments | ForEach-Object {
        Add-Content -LiteralPath $actionLog -Value $_ -Encoding UTF8
        Write-Output $_
    }
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        $exitCode = $code
        throw "HikingGIS $Action 失败（退出码 $code）。"
    }
    Add-Content -LiteralPath $actionLog -Value 'exit=0' -Encoding UTF8
    Write-Host "操作日志：$actionLog"
    if (-not $Quiet) { Start-Sleep -Seconds 2 }
    exit 0
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    if ($actionLog) {
        try {
            Add-Content -LiteralPath $actionLog -Value "exit=$exitCode stage=$stage $($_.Exception.Message)" -Encoding UTF8
        } catch {
            Write-Host '无法追加失败日志。' -ForegroundColor Red
        }
        Write-Host "操作日志：$actionLog"
    }
    if (-not $Quiet) { [void](Read-Host '按回车关闭；不会关闭此前已运行的其他服务') }
    exit $exitCode
}
