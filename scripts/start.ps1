$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    $base = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"
    if (-not (Test-Path $base)) { $base = "python" }
    & $base -m venv .venv
    & $python -m pip install -r requirements.txt
}
if (-not (Test-Path ".env")) {
    Write-Error ".env yok. .env.example dosyasını kopyalayıp doldur."
}
$env:PYTHONPATH = Join-Path $root "src"
& $python -m anonim_itiraf.ctl start
