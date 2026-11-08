# Portable build toolchain for OpenMoonRay on Windows. Installs into D:\hdMoonray\tools, no admin, no system PATH changes.
# Usage: pwsh -File scripts\setup_tools.ps1 ; then dot-source scripts\env.ps1 in each build shell.
$ErrorActionPreference = 'Stop'
$root  = Split-Path $PSScriptRoot -Parent
$tools = Join-Path $root 'tools'
New-Item -ItemType Directory -Force $tools | Out-Null

$pkgs = @(
    @{ name = 'cmake'; url = 'https://github.com/Kitware/CMake/releases/download/v4.3.6/cmake-4.3.6-windows-x86_64.zip' },
    @{ name = 'ninja'; url = 'https://github.com/ninja-build/ninja/releases/download/v1.13.2/ninja-win.zip' },
    @{ name = 'ispc';  url = 'https://github.com/ispc/ispc/releases/download/v1.26.0/ispc-v1.26.0-windows.zip' },
    @{ name = 'oidn';  url = 'https://github.com/RenderKit/oidn/releases/download/v2.3.3/oidn-2.3.3.x64.windows.zip' },
    @{ name = 'winflexbison'; url = 'https://github.com/lexxmark/winflexbison/releases/download/v2.5.25/win_flex_bison-2.5.25.zip' }
)
foreach ($p in $pkgs) {
    $dest = Join-Path $tools $p.name
    if (Test-Path $dest) { Write-Host "skip $($p.name) (exists)"; continue }
    $zip = Join-Path $env:TEMP ("omr_" + [IO.Path]::GetFileName($p.url))
    Write-Host "download $($p.url)"
    Invoke-WebRequest $p.url -OutFile $zip
    $tmp = "$dest.tmp"
    Expand-Archive $zip -DestinationPath $tmp -Force
    # Flatten single top-level folder so binaries sit at <tool>\bin or <tool>\.
    $kids = Get-ChildItem $tmp
    if ($kids.Count -eq 1 -and $kids[0].PSIsContainer) { Move-Item $kids[0].FullName $dest; Remove-Item $tmp } else { Move-Item $tmp $dest }
    Remove-Item $zip
}

$vcpkg = Join-Path $tools 'vcpkg'
if (-not (Test-Path $vcpkg)) {
    git clone https://github.com/microsoft/vcpkg.git $vcpkg
    & "$vcpkg\bootstrap-vcpkg.bat" -disableMetrics
}
Write-Host 'tools ready'
