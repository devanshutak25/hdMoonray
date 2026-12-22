# Export the Windows port (branch `win` in src\openmoonray and its submodules) to patches\, one mailbox per repo.
# Run after committing in src\openmoonray, then commit patches\ here. scripts\setup_source.ps1 applies them.
# Usage: pwsh -File scripts\export_patches.ps1
$ErrorActionPreference = 'Stop'; $PSNativeCommandUseErrorActionPreference = $true
$root = Split-Path $PSScriptRoot -Parent
$src  = Join-Path $root 'src\openmoonray'
$out  = Join-Path $root 'patches'
$base = (Get-Content (Join-Path $out 'UPSTREAM')).Trim()

Get-ChildItem $out -Recurse -Filter *.patch | Remove-Item
# The superproject is a plain diff: its commits mostly move submodule pointers to commits only this checkout has.
git -C $src diff --binary --full-index --ignore-submodules "--output=$out\openmoonray.patch" $base HEAD

foreach ($line in git -C $src ls-tree -r $base | Where-Object { $_ -match '^160000 ' }) {
    $meta, $path = $line -split "`t", 2
    $pin = ($meta -split ' ')[2]
    $repo = Join-Path $src $path
    if (-not (Test-Path (Join-Path $repo '.git'))) { continue }
    if ((git -C $repo rev-parse --abbrev-ref HEAD) -ne 'win') { continue }
    $count = [int](git -C $repo rev-list --count "$pin..HEAD")
    if ($count -eq 0) { continue }
    $file = Join-Path $out "$path.patch"
    New-Item -ItemType Directory -Force (Split-Path $file) | Out-Null
    git -C $repo format-patch --quiet --binary --full-index --zero-commit --no-signature "--output=$file" "$pin..HEAD"
    Write-Host "$path`: $count commits"
}
