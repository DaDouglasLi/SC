param([string]$Python = 'D:\miniconda\python.exe')
$ErrorActionPreference = 'Stop'
$workspaceRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $workspaceRoot
$env:TEMP = Join-Path $workspaceRoot '.local\tmp'
$env:TMP = $env:TEMP
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$cache = Join-Path $workspaceRoot '.local\cache\pip'
$servicePython = Join-Path $workspaceRoot '.local\studio\venv\Scripts\python.exe'
New-Item -ItemType Directory -Path $env:TEMP,$cache -Force | Out-Null
if (-not (Test-Path -LiteralPath $servicePython)) {
    & $Python -X utf8 -B -m venv --without-pip (Join-Path $workspaceRoot '.local\studio\venv')
    if ($LASTEXITCODE -ne 0) { throw 'Unable to create the sc-local environment.' }
}
& $Python -X utf8 -B -m pip --python $servicePython install --isolated --only-binary=:all: --cache-dir $cache -r (Join-Path $PSScriptRoot 'service-requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Unable to install the locked service dependencies.' }
Write-Output 'Service environment ready; no user-level packages were installed.'
