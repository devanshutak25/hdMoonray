# Replace git symlinks (checked out as text files because core.symlinks=false) with directory junctions.
# Junctions need no admin/Developer Mode. skip-worktree keeps `git status` clean.
# Usage: pwsh -File scripts\fix_symlinks.ps1 [-Root D:\hdMoonray\src\openmoonray]
param([string]$Root = (Join-Path (Split-Path $PSScriptRoot -Parent) 'src\openmoonray'))
$ErrorActionPreference = 'Stop'

$repos = @($Root) + (git -C $Root submodule --quiet foreach --recursive 'echo $displaypath' | ForEach-Object { Join-Path $Root $_ })
foreach ($repo in $repos) {
    $links = git -C $repo ls-files -s | Where-Object { $_ -match '^120000 ' } | ForEach-Object { ($_ -split "`t", 2)[1] }
    foreach ($rel in $links) {
        $link = Join-Path $repo $rel
        $item = Get-Item -LiteralPath $link -Force -ErrorAction SilentlyContinue
        if ($item -and $item.LinkType) { continue }          # already a junction/symlink
        $target = (git -C $repo cat-file -p "HEAD:$rel").Trim()
        $abs = [IO.Path]::GetFullPath((Join-Path (Split-Path $link) $target))
        if (-not (Test-Path -LiteralPath $abs -PathType Container)) { Write-Warning "skip $rel -> $target (not a directory)"; continue }
        Remove-Item -LiteralPath $link -Force
        New-Item -ItemType Junction -Path $link -Target $abs | Out-Null
        git -C $repo update-index --skip-worktree -- $rel
        # Keep `git add -A` from walking into the junction and committing copies of its target.
        $exclude = Join-Path (git -C $repo rev-parse --absolute-git-dir) 'info\exclude'
        if (-not (Select-String -Path $exclude -SimpleMatch "/$rel/" -Quiet -ErrorAction SilentlyContinue)) { Add-Content $exclude "/$rel/" }
        Write-Host "junction $repo\$rel -> $abs"
    }
}
