# Clone OpenMoonRay at the commit in patches\UPSTREAM and apply the Windows port from patches\ (branch `win`).
# Usage: pwsh -File scripts\setup_source.ps1 [-Dest <dir>]     (default: src\openmoonray, must not exist)
param([string]$Dest = (Join-Path (Split-Path $PSScriptRoot -Parent) 'src\openmoonray'))
$ErrorActionPreference = 'Stop'; $PSNativeCommandUseErrorActionPreference = $true
$root    = Split-Path $PSScriptRoot -Parent
$patches = Join-Path $root 'patches'
$base    = (Get-Content (Join-Path $patches 'UPSTREAM')).Trim()
if (Test-Path $Dest) { throw "$Dest already exists" }

# Same checkout whatever the user's git config: patches are LF, and links become junctions in fix_symlinks.ps1.
$gitcfg = @('-c', 'core.autocrlf=false', '-c', 'core.symlinks=false', '-c', 'core.longpaths=true')
$who    = @('-c', 'user.name=hdMoonray setup', '-c', 'user.email=setup@localhost', '-c', 'commit.gpgsign=false')

git @gitcfg clone --no-checkout https://github.com/OpenMoonRay/openmoonray.git $Dest
git -C $Dest @gitcfg checkout -q -b win $base

$ported = Get-ChildItem $patches -Recurse -Filter *.patch | Where-Object Name -ne 'openmoonray.patch' |
    ForEach-Object { [IO.Path]::GetRelativePath($patches, $_.FullName).Replace('\', '/') -replace '\.patch$' }
# Only what the build uses: the other submodules are off in the presets.
git -C $Dest @gitcfg submodule update --init --jobs 8 -- @ported 'moonray/hydra/moonray_sdr_plugins'

foreach ($path in $ported) {
    $repo = Join-Path $Dest $path
    git -C $repo @gitcfg checkout -q -b win
    git -C $repo @gitcfg @who am --quiet --empty=drop --keep-cr --whitespace=nowarn (Join-Path $patches "$path.patch")
    Write-Host "patched $path"
}
git -C $Dest @gitcfg apply --index --whitespace=nowarn (Join-Path $patches 'openmoonray.patch')
git -C $Dest @gitcfg @who commit -q -a -m 'Windows port'

# moonray_dcc_plugins has '::' in its file names, which Windows can't check out: fetch the objects only.
# scripts\stage_houdini.py reads them from there.
$dcc = 'moonray/moonray_dcc_plugins'
$pin = '1f90953259424508873c925ef7d7f75b1bfeff0f'  # HDAs for openmoonray 2026.29.1, newer than UPSTREAM's pin
git clone --no-checkout https://github.com/OpenMoonRay/moonray_dcc_plugins.git (Join-Path $Dest $dcc)
git -C (Join-Path $Dest $dcc) update-ref --no-deref HEAD $pin

& (Join-Path $PSScriptRoot 'fix_symlinks.ps1') -Root $Dest
Copy-Item (Join-Path $PSScriptRoot 'CMakeUserPresets.json') $Dest
Write-Host "source ready in $Dest"
