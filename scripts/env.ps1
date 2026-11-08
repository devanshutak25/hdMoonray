# Dot-source in a build shell: . D:\hdMoonray\scripts\env.ps1
# Puts the portable toolchain on PATH and loads the MSVC x64 environment (VS 2022 Build Tools).
$root  = Split-Path $PSScriptRoot -Parent
$tools = Join-Path $root 'tools'
$env:VCPKG_ROOT = Join-Path $tools 'vcpkg'
$env:VCPKG_DISABLE_METRICS = '1'
# Keep vcpkg build trees and binary cache on D: (C: is small).
$env:VCPKG_DEFAULT_BINARY_CACHE = Join-Path $root 'build\vcpkg-cache'
New-Item -ItemType Directory -Force $env:VCPKG_DEFAULT_BINARY_CACHE | Out-Null
$env:PATH = @("$tools\cmake\bin", "$tools\ninja", "$tools\ispc\bin", "$tools\winflexbison", "$tools\oidn\bin", $env:VCPKG_ROOT, $env:PATH) -join ';'

if (-not (Get-Command cl.exe -ErrorAction SilentlyContinue)) {
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    $env:PATH += ";$(Split-Path $vswhere)"  # vcvars64.bat calls vswhere itself
    $vs = & $vswhere -version '[17.0,18.0)' -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath | Select-Object -First 1
    if (-not $vs) { throw 'VS 2022 C++ build tools not found' }
    # Import vcvars64 environment into this PowerShell session.
    cmd /c "`"$vs\VC\Auxiliary\Build\vcvars64.bat`" >nul && set" | ForEach-Object {
        if ($_ -match '^([^=]+)=(.*)$') { Set-Item "env:$($Matches[1])" $Matches[2] }
    }
}
