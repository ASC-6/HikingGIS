param([string]$EvidenceName = ('pc-' + [guid]::NewGuid().ToString('N').Substring(0,6)), [switch]$Regression, [switch]$Wugongshan, [switch]$EarthSearch, [switch]$EarthSearchG3)
$ErrorActionPreference = 'Stop'
if ($EvidenceName -notmatch '^[a-z0-9-]+$') { throw 'EvidenceName must be a simple local directory name.' }
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$run = Join-Path $repo ('backend/storage/b211-' + [guid]::NewGuid().ToString('N').Substring(0,6))
$version = if ($EarthSearch -or $EarthSearchG3) { 'v2.12.1' } elseif ($Wugongshan) { 'v2.12.0' } else { 'v2.11.0' }
$images = if ($Regression) { Join-Path $run 'regression' } else { Join-Path $repo "docs/$version/screenshots/$EvidenceName" }
if (Test-Path -LiteralPath $images) { throw 'Existing screenshot run is preserved. Choose a new evidence name.' }
[void][IO.Directory]::CreateDirectory($run)
[void][IO.Directory]::CreateDirectory($images)
$python = 'E:\Python\python.exe'
$node = (Get-Command node.exe -CommandType Application -All | Select-Object -First 1).Path
$chrome = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
$env:PYTHONPATH = "$repo\backend\.deps;$repo\backend;$repo\scripts\windows"
$env:PYTHONIOENCODING = 'utf-8'
$env:VITE_API_BASE_URL = 'http://127.0.0.1:8029'
$env:HTTP_PROXY = 'http://127.0.0.1:1'
$env:HTTPS_PROXY = $env:HTTP_PROXY
$env:ALL_PROXY = $env:HTTP_PROXY
$env:NO_PROXY = '127.0.0.1,localhost'
$env:HIKINGGIS_BROWSER_PORT = '9226'
$env:HIKINGGIS_CAPTURE_RUN = $run
$env:HIKINGGIS_V211_FIXTURE_ROOT = Join-Path $run 'store'
$env:HIKINGGIS_V211_SCREENSHOTS = $images
$env:HIKINGGIS_EVIDENCE_DIR = $images
$env:HIKINGGIS_V212_FIXTURE = if ($Wugongshan) { '1' } else { '0' }
$env:HIKINGGIS_CDSE_ACCESS_TOKEN = ''
& $python -c "from winjob import listener_pid; assert all(listener_pid(p) is None for p in (5199,8029,9226))"
if ($LASTEXITCODE) { throw 'An isolated test port is occupied.' }
[IO.File]::WriteAllText((Join-Path $images 'browser-run.txt'),$run)
[IO.File]::WriteAllText((Join-Path $run 'vite.mjs'),@'
import { resolve } from 'node:path'
import { createServer } from '../../../frontend/node_modules/vite/dist/node/index.js'
const vite = await createServer({
  root: process.cwd(), cacheDir: resolve(process.env.HIKINGGIS_CAPTURE_RUN, 'vite-cache'),
  server: { host: '127.0.0.1', port: 5199, strictPort: true },
})
await vite.listen()
'@)
$own = @()
try {
    $chromeArgs = @(
        "--user-data-dir=$run/chrome", '--headless=new', '--remote-debugging-port=9226', '--no-first-run',
        '--disable-background-networking', '--disable-extensions', '--disable-renderer-backgrounding',
        '--disable-background-timer-throttling', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'
    )
    if (($EarthSearch -or $EarthSearchG3) -and -not $Regression) {
        $backendArgs = @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8029')
    } else {
        $chromeArgs += '--proxy-server=http://127.0.0.1:1'
        $backendArgs = @('scripts/v211_browser_fixture.py')
    }
    if ($EarthSearchG3 -and -not $Regression) { $chromeArgs += '--proxy-server=http://127.0.0.1:1' }
    $own += Start-Process -FilePath $chrome -ArgumentList ($chromeArgs + 'about:blank') -PassThru -WindowStyle Hidden -RedirectStandardError "$run/chrome.log"
    $own += Start-Process -FilePath $python -ArgumentList $backendArgs -PassThru -WindowStyle Hidden -RedirectStandardOutput "$run/backend.log" -RedirectStandardError "$run/backend-errors.log"
    $own += Start-Process -FilePath $node -WorkingDirectory "$repo/frontend" -ArgumentList "`"$run/vite.mjs`"" -PassThru -WindowStyle Hidden -RedirectStandardOutput "$run/vite.log" -RedirectStandardError "$run/vite-errors.log"
    foreach ($url in 'http://127.0.0.1:9226/json/version','http://127.0.0.1:8029/api/sentinel/status','http://127.0.0.1:5199/') {
        $ready = $false
        for ($i = 0; $i -lt 24; $i++) {
            try {
                if ((Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 2).StatusCode -eq 200) {
                    $ready = $true
                    break
                }
            } catch { Start-Sleep -Milliseconds 350 }
        }
        if (-not $ready) { throw "Local test surface not ready: $url. Logs: $run" }
    }
    if ($Regression) {
        Write-Output "Regression artifacts: $images"
        & $node scripts/verify-v290-browser.mjs --pc-only 2>&1 | Tee-Object "$run/acceptance.log"
    } elseif ($EarthSearchG3) {
        & $node scripts/verify-v2121-g3.mjs 2>&1 | Tee-Object "$run/acceptance.log"
    } elseif ($EarthSearch) {
        & $node scripts/verify-v2121-browser.mjs 2>&1 | Tee-Object "$run/acceptance.log"
    } else {
        & $node scripts/verify-v211-browser.mjs 2>&1 | Tee-Object "$run/acceptance.log"
    }
    exit $LASTEXITCODE
} finally {
    foreach ($process in $own) {
        if (-not $process.HasExited) { $process.Kill() }
    }
}
