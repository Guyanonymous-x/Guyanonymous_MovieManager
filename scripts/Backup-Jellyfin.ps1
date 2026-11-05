<#
.SYNOPSIS
    Back up Jellyfin's database and settings to a dated folder.

.DESCRIPTION
    Reads paths from config.json in the project folder (never committed to git).
    Stops Jellyfin cleanly through its API (if an API key is set) or asks you to
    stop it, copies the important folders with robocopy, checks the database
    copies, restarts Jellyfin, and keeps only the newest backups.

    Folders copied from the Jellyfin data folder:
        config, data, plugins, root          (always)
        metadata                             (only if include_metadata_images is true; can be large)
    Never copied: cache, log, transcodes (Jellyfin rebuilds these).

.PARAMETER DryRun
    Show what would be copied and deleted, without stopping Jellyfin or copying anything.

.PARAMETER NoRestart
    Leave Jellyfin stopped afterwards (used by Restore-Jellyfin.ps1).

.PARAMETER Label
    Extra text added to the backup folder name, for example "pre-restore".

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\Backup-Jellyfin.ps1 -DryRun
    powershell -ExecutionPolicy Bypass -File scripts\Backup-Jellyfin.ps1
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$NoRestart,
    [string]$Label = "",
    [string]$ConfigPath = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
if (-not $ConfigPath) { $ConfigPath = Join-Path $ProjectRoot "config.json" }
if (-not (Test-Path -LiteralPath $ConfigPath)) {
    throw "No config.json found at $ConfigPath. Copy config.example.json to config.json and fill it in."
}
$cfg = Get-Content -LiteralPath $ConfigPath -Raw | ConvertFrom-Json
$jf = $cfg.jellyfin
$DataDir = $jf.data_dir
$Dest = $cfg.backup.destination
$KeepLast = 10
if ($cfg.backup.keep_last) { $KeepLast = [int]$cfg.backup.keep_last }
$IncludeMetadata = [bool]$cfg.backup.include_metadata_images

if (-not $DataDir -or -not (Test-Path -LiteralPath $DataDir)) { throw "Jellyfin data_dir not found: '$DataDir'" }
if (-not $Dest) { throw "backup.destination is not set in config.json" }
if ($Dest.TrimEnd('\').StartsWith($DataDir.TrimEnd('\'), [StringComparison]::OrdinalIgnoreCase)) {
    throw "The backup destination must not be inside the Jellyfin data folder."
}

$Folders = @("config", "data", "plugins", "root")
if ($IncludeMetadata) { $Folders += "metadata" }

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$name = "Jellyfin-backup-$stamp"
if ($Label) { $name += "-" + ($Label -replace '[^\w-]', '') }
$Target = Join-Path $Dest $name

function Get-JellyfinProcess {
    Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match '^jellyfin$' }
}

function Stop-Jellyfin {
    $procs = @(Get-JellyfinProcess)
    if ($procs.Count -eq 0) { Write-Host "Jellyfin is not running."; return $false }
    $stopped = $false
    if ($jf.api_key -and $jf.api_key -notmatch 'PASTE') {
        Write-Host "Asking Jellyfin to shut down through its API..."
        try {
            Invoke-RestMethod -Method Post -Uri ($jf.url.TrimEnd('/') + "/System/Shutdown") `
                -Headers @{ "X-Emby-Token" = $jf.api_key } -TimeoutSec 30 | Out-Null
            $stopped = $true
        } catch {
            Write-Warning "API shutdown failed: $($_.Exception.Message)"
        }
    }
    if (-not $stopped) {
        Write-Host ""
        Write-Host "Please stop Jellyfin yourself now (tray icon > Exit, or close its window)." -ForegroundColor Yellow
        Read-Host "Press Enter once it has stopped"
    }
    $deadline = (Get-Date).AddSeconds(120)
    while ((@(Get-JellyfinProcess).Count -gt 0) -and ((Get-Date) -lt $deadline)) { Start-Sleep -Seconds 2 }
    if (@(Get-JellyfinProcess).Count -gt 0) { throw "Jellyfin is still running after 2 minutes; backup cancelled, nothing copied." }
    Write-Host "Jellyfin has stopped."
    return $true
}

function Start-JellyfinAgain {
    if ($NoRestart) { Write-Host "Leaving Jellyfin stopped (-NoRestart)."; return }
    if ($jf.start_command -and (Test-Path -LiteralPath $jf.start_command)) {
        Write-Host "Starting Jellyfin again..."
        Start-Process -FilePath $jf.start_command -WorkingDirectory (Split-Path -Parent $jf.start_command)
    } else {
        Write-Host "Start Jellyfin again yourself (start_command is not set in config.json)." -ForegroundColor Yellow
    }
}

Write-Host "Jellyfin data folder : $DataDir"
Write-Host "Backup will go to    : $Target"
Write-Host "Folders              : $($Folders -join ', ')"

if ($DryRun) {
    Write-Host "`n-DryRun: listing only. Jellyfin is not stopped and nothing is copied.`n" -ForegroundColor Cyan
    foreach ($f in $Folders) {
        $src = Join-Path $DataDir $f
        if (Test-Path -LiteralPath $src) {
            $items = Get-ChildItem -LiteralPath $src -Recurse -File -ErrorAction SilentlyContinue
            $mb = [math]::Round((($items | Measure-Object Length -Sum).Sum) / 1MB, 1)
            Write-Host ("  {0,-10} {1,8} files {2,10} MB" -f $f, $items.Count, $mb)
        } else {
            Write-Host ("  {0,-10} (not present, skipped)" -f $f)
        }
    }
    $old = @(Get-ChildItem -LiteralPath $Dest -Directory -Filter "Jellyfin-backup-*" -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -Skip ($KeepLast - 1))
    if ($old.Count) { Write-Host "`nWould remove older backups: $($old.Name -join ', ')" }
    exit 0
}

$wasRunning = Stop-Jellyfin
try {
    New-Item -ItemType Directory -Force -Path $Target | Out-Null
    foreach ($f in $Folders) {
        $src = Join-Path $DataDir $f
        if (-not (Test-Path -LiteralPath $src)) { Write-Host "  $f not present, skipped"; continue }
        Write-Host "Copying $f ..."
        & robocopy $src (Join-Path $Target $f) /E /COPY:DAT /DCOPY:DAT /R:2 /W:2 /NFL /NDL /NP /NJH | Out-Host
        if ($LASTEXITCODE -ge 8) { throw "robocopy failed copying $f (exit code $LASTEXITCODE)" }
    }

    # Check the database copies are readable SQLite files.
    $py = Get-Command python -ErrorAction SilentlyContinue
    $dbs = Get-ChildItem -LiteralPath (Join-Path $Target "data") -Filter *.db -File -ErrorAction SilentlyContinue
    foreach ($db in $dbs) {
        if ($py) {
            $res = & python -c "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); print(c.execute('pragma quick_check').fetchone()[0])" $db.FullName
            Write-Host ("  check {0}: {1}" -f $db.Name, $res)
            if ($res -ne "ok") { Write-Warning "$($db.Name) did not pass the check; keep an older backup too." }
        } else {
            Write-Host ("  copied {0} ({1} MB); install Python to have it checked" -f $db.Name, [math]::Round($db.Length / 1MB, 1))
        }
    }

    $info = [ordered]@{
        created      = (Get-Date).ToString("s")
        jellyfin_dir = $DataDir
        folders      = $Folders
        label        = $Label
    }
    $info | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $Target "backup-info.json") -Encoding UTF8
    Write-Host "`nBackup complete: $Target" -ForegroundColor Green
}
finally {
    if ($wasRunning) { Start-JellyfinAgain }
}

# Keep only the newest backups.
$old = @(Get-ChildItem -LiteralPath $Dest -Directory -Filter "Jellyfin-backup-*" | Sort-Object Name -Descending | Select-Object -Skip $KeepLast)
foreach ($o in $old) {
    Write-Host "Removing old backup $($o.Name)"
    Remove-Item -LiteralPath $o.FullName -Recurse -Force
}
