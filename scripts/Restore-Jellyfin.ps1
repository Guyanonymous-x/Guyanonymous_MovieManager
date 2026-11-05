<#
.SYNOPSIS
    Restore Jellyfin's database and settings from a backup made by Backup-Jellyfin.ps1.

.DESCRIPTION
    1. Makes a fresh "pre-restore" backup of the current state (so a restore can be undone).
    2. Leaves Jellyfin stopped.
    3. Replaces the backed-up folders in the Jellyfin data folder with the backup's copies.
    4. Starts Jellyfin again.

    You must type RESTORE to confirm.

.PARAMETER BackupPath
    The backup folder to restore, e.g. ...\Jellyfin-backup-20261105-201500
    Leave empty to pick from a list.

.PARAMETER DryRun
    Show what would be replaced without changing anything.
#>
[CmdletBinding()]
param(
    [string]$BackupPath = "",
    [switch]$DryRun,
    [string]$ConfigPath = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
if (-not $ConfigPath) { $ConfigPath = Join-Path $ProjectRoot "config.json" }
$cfg = Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json
$jf = $cfg.jellyfin
$DataDir = $jf.data_dir
$Dest = $cfg.backup.destination

if (-not $BackupPath) {
    $list = @(Get-ChildItem -LiteralPath $Dest -Directory -Filter "Jellyfin-backup-*" | Sort-Object Name -Descending)
    if ($list.Count -eq 0) { throw "No backups found in $Dest" }
    for ($i = 0; $i -lt $list.Count; $i++) { Write-Host ("  [{0}] {1}" -f ($i + 1), $list[$i].Name) }
    $pick = Read-Host "Number of the backup to restore"
    $BackupPath = $list[[int]$pick - 1].FullName
}
if (-not (Test-Path -LiteralPath (Join-Path $BackupPath "backup-info.json"))) {
    throw "$BackupPath does not look like a complete backup (backup-info.json missing)."
}
$info = Get-Content -LiteralPath (Join-Path $BackupPath "backup-info.json") -Raw | ConvertFrom-Json
$Folders = @($info.folders | Where-Object { Test-Path -LiteralPath (Join-Path $BackupPath $_) })

Write-Host "Restore from : $BackupPath (made $($info.created))"
Write-Host "Into         : $DataDir"
Write-Host "Replacing    : $($Folders -join ', ')"
if ($DryRun) { Write-Host "`n-DryRun: nothing changed." -ForegroundColor Cyan; exit 0 }

$answer = Read-Host "Type RESTORE to continue"
if ($answer -cne "RESTORE") { Write-Host "Cancelled."; exit 1 }

# Safety copy of the current state; this also stops Jellyfin and leaves it stopped.
& (Join-Path $PSScriptRoot "Backup-Jellyfin.ps1") -NoRestart -Label "pre-restore" -ConfigPath $ConfigPath
if (-not $?) { throw "Safety backup failed; nothing was restored." }

foreach ($f in $Folders) {
    Write-Host "Restoring $f ..."
    & robocopy (Join-Path $BackupPath $f) (Join-Path $DataDir $f) /MIR /COPY:DAT /DCOPY:DAT /R:2 /W:2 /NFL /NDL /NP /NJH | Out-Host
    if ($LASTEXITCODE -ge 8) { throw "robocopy failed restoring $f (exit code $LASTEXITCODE). The pre-restore backup is in $Dest." }
}
Write-Host "`nRestore complete." -ForegroundColor Green

if ($jf.start_command -and (Test-Path -LiteralPath $jf.start_command)) {
    Start-Process -FilePath $jf.start_command -WorkingDirectory (Split-Path -Parent $jf.start_command)
    Write-Host "Jellyfin is starting."
} else {
    Write-Host "Start Jellyfin again yourself." -ForegroundColor Yellow
}
