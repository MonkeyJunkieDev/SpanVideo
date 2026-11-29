# Re-render every video whose framing uses "ai" (picks up new or removed AI-fill\<name>_filled.* files).
$fr = Get-Content (Join-Path $PSScriptRoot "framing.json") -Raw | ConvertFrom-Json
$names = $fr.PSObject.Properties | Where-Object { $_.Name -notlike '_*' -and $_.Value.fill -eq 'ai' } | ForEach-Object Name
Write-Host "Re-rendering: $($names -join ', ')"
& (Join-Path $PSScriptRoot "render_all.ps1") -Redo -Only $names
