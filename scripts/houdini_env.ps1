# Dot-source before launching Houdini/husk from this shell: . D:\hdMoonray\scripts\houdini_env.ps1
# (The Houdini package in packages/ does the same for a normal Houdini launch.)
$root = Split-Path $PSScriptRoot -Parent
. (Join-Path $PSScriptRoot 'moonray_env.ps1')
$hd = Join-Path $root 'install\houdini'
$env:PATH = "$hd\bin;$env:PATH"
$env:PXR_PLUGINPATH_NAME = "$hd\plugin\pxr;$env:PXR_PLUGINPATH_NAME"
$env:HOUDINI_PATH = "$hd\plugin\houdini;&"
