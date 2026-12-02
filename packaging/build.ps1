param(
    [switch] $SkipArchive,
    [string] $PythonExe = ''
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $projectRoot
try {
    if (-not $PythonExe) {
        if (Test-Path .\.venv\Scripts\python.exe) {
            $PythonExe = '.\.venv\Scripts\python.exe'
        } else {
            $PythonExe = (Get-Command python -ErrorAction Stop).Source
        }
    }
    $lockedDeps = Join-Path $projectRoot 'experiments\output\finish-locked'
    $extraPaths = @((Join-Path $projectRoot 'src'), (Join-Path $projectRoot 'scripts'))
    if ((-not (Test-Path .\.venv\Scripts\python.exe)) -and (Test-Path $lockedDeps)) {
        $extraPaths += $lockedDeps
    }
    $prevPythonPath = $env:PYTHONPATH
    $env:PYTHONPATH = if ($prevPythonPath) { ($extraPaths -join ';') + ';' + $prevPythonPath } else { $extraPaths -join ';' }
    try {
        if (Test-Path dist\SafeFlow) {
            Remove-Item -LiteralPath dist\SafeFlow -Recurse -Force
        }
        & $PythonExe -m PyInstaller --noconfirm packaging/SafeFlow.spec
        if ($LASTEXITCODE -ne 0) { throw '打包失败' }
        Copy-Item -LiteralPath docs\desktop-guide.md -Destination dist\SafeFlow\使用说明.md -Force
        Copy-Item -LiteralPath docs\release-notes-r62.md -Destination dist\SafeFlow\版本说明.md -Force
        Copy-Item -LiteralPath third-party -Destination dist\SafeFlow\third-party -Recurse -Force
        & $PythonExe packaging/collect_notices.py dist/SafeFlow
        if ($LASTEXITCODE -ne 0) { throw '依赖声明收集失败' }
        if (-not $SkipArchive) {
            Compress-Archive -Path dist\SafeFlow -DestinationPath dist\SafeFlow-R6.2-Windows-x64.zip -Force
            $hash = (Get-FileHash -LiteralPath dist\SafeFlow-R6.2-Windows-x64.zip -Algorithm SHA256).Hash.ToLowerInvariant()
            Set-Content -LiteralPath dist\SafeFlow-R6.2-Windows-x64.zip.sha256 -Value "$hash  SafeFlow-R6.2-Windows-x64.zip" -Encoding Ascii
        }
    } finally {
        $env:PYTHONPATH = $prevPythonPath
    }
} finally { Pop-Location }
