$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = '.\.venv\Scripts\python.exe'
if (!(Test-Path $python)) {
    if (Get-Command py -ErrorAction SilentlyContinue) { py -3 -m venv .venv }
    else { python -m venv .venv }
    if ($LASTEXITCODE) { throw 'Python 3.11+ required' }
}
& $python -m pip install -r requirements.lock
if ($LASTEXITCODE) { throw 'Dependency installation failed' }
& $python -m pip install --no-build-isolation --no-deps .
if ($LASTEXITCODE) { throw 'Package installation failed' }
& $python freeze.py
if ($LASTEXITCODE) { throw 'Build failed' }
& .\dist\libregram.exe --version
if ($LASTEXITCODE) { throw 'Smoke test failed' }
