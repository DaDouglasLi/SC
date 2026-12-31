# Prepare only project-local dependencies. Does not edit global PATH or user Python.
param([switch]$SpineLicensed)
$ErrorActionPreference='Stop'
$scRoot=[IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
function ScPath([string]$relative){
 $result=[IO.Path]::GetFullPath((Join-Path $scRoot $relative))
 if(-not $result.StartsWith($scRoot+'\')){throw 'Path escaped sc'}
 return $result
}
$env:npm_config_cache=ScPath '.local\cache\npm'
$env:TEMP=ScPath '.local\tmp';$env:TMP=$env:TEMP
$env:PLAYWRIGHT_BROWSERS_PATH=ScPath '.local\browsers'
$env:NODE_COMPILE_CACHE=ScPath '.local\cache\node'
$env:PYTHONDONTWRITEBYTECODE='1'
foreach($p in @('.local\bin','.local\tmp','.local\vendor')){New-Item -ItemType Directory -Force -Path (ScPath $p)|Out-Null}
$scNode=(Get-Command node.exe).Source
$scNpm=(Get-Command npm.cmd).Source
& $scNpm install --prefix (ScPath 'pipeline\renderer') --ignore-scripts --no-audit --no-fund
if($LASTEXITCODE){throw 'Renderer dependency installation failed'}
& $scNpm install --prefix (ScPath '.local\media') --ignore-scripts --no-audit --no-fund '@ffmpeg-installer/win32-x64@4.1.0' '@ffprobe-installer/win32-x64@5.1.0'
if($LASTEXITCODE){throw 'Media dependency installation failed'}
$scBrowser=Join-Path $env:ProgramFiles 'Google\Chrome\Application\chrome.exe'
if(-not(Test-Path -LiteralPath $scBrowser)){
 & $scNode (ScPath 'pipeline\renderer\node_modules\playwright\cli.js') install chromium
 if($LASTEXITCODE){throw 'Browser installation failed'}
 $scBrowser=& $scNode -e "console.log(require(process.argv[1]).chromium.executablePath())" (ScPath 'pipeline\renderer\node_modules\playwright')
}
$scConfig=@{node=$scNode;browser=$scBrowser;ffmpeg=(ScPath '.local\media\node_modules\@ffmpeg-installer\win32-x64\ffmpeg.exe');ffprobe=(ScPath '.local\media\node_modules\@ffprobe-installer\win32-x64\ffprobe.exe');playwright_module=(ScPath 'pipeline\renderer\node_modules\playwright')}
[IO.File]::WriteAllText((ScPath '.local\toolchain.json'),($scConfig|ConvertTo-Json),[Text.UTF8Encoding]::new($false))
$scRuntime=ScPath 'pipeline\renderer\vendor\enza-native\live-engine.js'
if(-not(Test-Path -LiteralPath $scRuntime)){throw 'Pinned original runtime missing; restore the verified baseline. Do not fetch latest or switch backends.'}
if((Get-FileHash -LiteralPath $scRuntime -Algorithm SHA256).Hash -ne 'D19CF67B77D42419A82B77AF4FC33E958F7C62AB9DA33F5A9E1A34FA6FB053FD'){throw 'Pinned runtime checksum mismatch'}
Write-Output 'Toolchain ready. Uses the pinned native runtime; does not install legacy/4.2 backends. Preserve source records and applicable licenses.'
