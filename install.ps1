$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$venv = Join-Path $env:LOCALAPPDATA 'LibreGram-venv'
if (Get-Command py -ErrorAction SilentlyContinue) { py -3 -m venv $venv }
else { python -m venv $venv }
if ($LASTEXITCODE) { throw 'Python 3.11+ required' }
$bin = Join-Path $venv 'Scripts'
$python = Join-Path $bin 'python.exe'
& $python -m pip install -r requirements.txt
if ($LASTEXITCODE) { throw 'Dependency installation failed' }
& $python -m pip install --no-deps --force-reinstall .
if ($LASTEXITCODE) { throw 'Installation failed' }
$old = [Environment]::GetEnvironmentVariable('Path', 'User')
if (($old -split ';') -notcontains $bin) {
    [Environment]::SetEnvironmentVariable('Path', "$old;$bin".TrimStart(';'), 'User')
}
$env:Path = "$env:Path;$bin"
& "$bin\libregram.exe" --version
