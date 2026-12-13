$ErrorActionPreference = 'Stop'

$sourceDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$rootDir   = Split-Path -Parent $sourceDir
$scriptPy  = Join-Path $sourceDir 'bioshock_legacy_text_tool.py'
$iconIco   = Join-Path $sourceDir 'app_icon.ico'
$exeName   = 'BioShock - Legacy Collection_TEXT_TOOL_Flego'
$buildDir  = Join-Path $sourceDir 'build'
$specDir   = $sourceDir

Write-Host "Building $exeName.exe ..." -ForegroundColor Cyan

python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --console `
    --icon $iconIco `
    --name $exeName `
    --distpath $rootDir `
    --workpath $buildDir `
    --specpath $specDir `
    --exclude-module numpy `
    --exclude-module matplotlib `
    --exclude-module cv2 `
    --exclude-module PyQt6 `
    --exclude-module PIL `
    --exclude-module vtk `
    --exclude-module customtkinter `
    --exclude-module capstone `
    --exclude-module cryptography `
    --exclude-module Crypto `
    --exclude-module fontTools `
    $scriptPy

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller zlyhal s kódom $LASTEXITCODE"
}

$exeOut = Join-Path $rootDir "$exeName.exe"
Write-Host "Hotovo: $exeOut" -ForegroundColor Green
