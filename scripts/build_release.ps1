# Builds MoonRay core and the three delegates from the present sources and installs them into build\v1_final, for
# scripts\package.py:
#   pwsh -File scripts\build_release.ps1 [-Jobs 8]
# Has build folders of its own (build\rel), so build\core and install\ stay as they are. A second run only builds what
# changed; delete build\rel first after edits of shared .ispc files, which ninja doesn't track.
param([int]$Jobs = 8)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
(Get-Process -Id $PID).PriorityClass = 'BelowNormal'  # what it starts inherits this
. $PSScriptRoot\env.ps1
$root = (Split-Path $PSScriptRoot -Parent).Replace('\', '/')
$prefix = "$root/build/v1_final"
$build = "$root/build/rel"  # short: ispc can't write paths of 260 characters, and MaterialX's shaders take 228 of them

function Build-Part($Name, $Preset, $Source, $Options) {
    if (-not (Test-Path "$build/$Name/build.ninja")) {
        Push-Location $Source  # where the presets are
        try { cmake --preset $Preset -B "$build/$Name" "-DCMAKE_INSTALL_PREFIX=$prefix/$Name" @Options } finally { Pop-Location }
    }
    cmake --build "$build/$Name" -j $Jobs
    # Only now, so that a failed build leaves the last install. Emptied, as files of older sources would be packaged.
    if (Test-Path "$prefix/$Name") { Remove-Item -Recurse -Force "$prefix/$Name" }
    cmake --install "$build/$Name" | Out-Null
}

Build-Part core win-core "$root\src\openmoonray" @()
foreach ($dcc in 'houdini', 'blender', 'maya') {
    # Linked again even if nothing changed: package.py compares their dates with the newest commit.
    if (Test-Path "$build/$dcc") { Get-ChildItem "$build/$dcc/hdMoonray" -Recurse -Filter *moonray*.dll | Remove-Item }
    Build-Part $dcc $dcc "$root\dcc" @("-DCMAKE_PREFIX_PATH=$prefix/core;$root/tools/oidn")
}
python "$root\scripts\stage_houdini.py" --dst "$prefix/houdini/plugin/houdini"
Write-Host "Installed into $prefix"
