param([switch] $SkipArchive)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $projectRoot
try {
    & .\.venv\Scripts\python.exe -m PyInstaller --noconfirm packaging/SafeFlow.spec
    if ($LASTEXITCODE -ne 0) { throw '打包失败' }
    Copy-Item -LiteralPath docs\desktop-guide.md -Destination dist\SafeFlow\使用说明.md -Force
    Copy-Item -LiteralPath docs\release-notes-r62.md -Destination dist\SafeFlow\版本说明.md -Force
    Copy-Item -LiteralPath third-party -Destination dist\SafeFlow\third-party -Recurse -Force
    & .\.venv\Scripts\python.exe packaging/collect_notices.py dist/SafeFlow
    if ($LASTEXITCODE -ne 0) { throw '依赖声明收集失败' }
    if (-not $SkipArchive) {
        Compress-Archive -Path dist\SafeFlow -DestinationPath dist\SafeFlow-R6.2-Windows-x64.zip -Force
    }
} finally { Pop-Location }
