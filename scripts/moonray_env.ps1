# Dot-source to run the Windows MoonRay build: . D:\hdMoonray\scripts\moonray_env.ps1
# Puts MoonRay, vcpkg and OIDN DLLs on PATH and points MoonRay at its shader DSOs.
param([string]$Install = (Join-Path (Split-Path $PSScriptRoot -Parent) 'install\core'))
$root = Split-Path $PSScriptRoot -Parent
$env:PATH = @(
    (Join-Path $Install 'bin'),
    (Join-Path $root 'build\vcpkg_installed\x64-windows\bin'),
    (Join-Path $root 'tools\oidn\bin'),
    $env:PATH
) -join ';'
$env:RDL2_DSO_PATH = Join-Path $Install 'rdl2dso'
$env:MOONRAY_CLASS_PATH = Join-Path $Install 'coredata'
