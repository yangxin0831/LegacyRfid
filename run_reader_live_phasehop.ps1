param(
    [ValidateSet("US","HK")]
    [string]$Profile = "US",
    [string]$Reader = "",
    [string]$Antennas = "1",
    [int]$Seconds = 60,
    [string]$Label = "",
    [double]$Criterion = 2.5,
    [string]$OutputDir = "output",
    [double]$Window = 20
)

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$exePath = Join-Path $PSScriptRoot "bin\Release\LegacyRfid.exe"
if (-not (Test-Path -LiteralPath $exePath)) {
    dotnet build -c Release --nologo
}

# Kill any orphaned LegacyRfid processes left by a previous interrupted run.
# Otherwise they hold the reader's LLRP connection and block the new collector.
$orphans = Get-Process -Name "LegacyRfid" -ErrorAction SilentlyContinue
if ($orphans) {
    Write-Host "=== Killing orphaned LegacyRfid processes from a previous run ===" -ForegroundColor Yellow
    foreach ($p in $orphans) {
        Write-Host ("  PID {0}  started {1}" -f $p.Id, $p.StartTime)
        Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Milliseconds 500
    Write-Host "  Done." -ForegroundColor Green
    Write-Host ""
}

function Get-LogTail {
    param([string[]]$Paths)
    $lines = @()
    foreach ($p in $Paths) {
        if (Test-Path -LiteralPath $p) {
            $lines += Get-Content -LiteralPath $p -Tail 20 -ErrorAction SilentlyContinue
        }
    }
    if ($lines.Count -eq 0) { return "(no collector log)" }
    return ($lines -join [Environment]::NewLine)
}

if ([string]::IsNullOrWhiteSpace($Reader)) {
    if ($Profile -eq "US") {
        $Reader = "192.168.1.206"
    } else {
        $Reader = "192.168.1.27"
    }
}

if ([string]::IsNullOrWhiteSpace($Label)) {
    $stamp = Get-Date -Format "yyyyMMdd_HHmmss"
    $Label = ("{0}_phasehop_{1}s_{2}" -f $Profile.ToLowerInvariant(), $Seconds, $stamp)
}

$outFull = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot $OutputDir))
New-Item -ItemType Directory -Force -Path $outFull | Out-Null
$before = Get-Date

$collectorArgs = @(
    "--reader", $Reader,
    "--antennas", $Antennas,
    "--output-dir", $outFull,
    "--label", $Label,
    "--seconds", "$Seconds",
    "--no-prompt"
)

if ($Profile -eq "US") {
    $collectorArgs += "--hopping"
} else {
    $collectorArgs += @("--frequency", "924.375")
}

Write-Host "=== RFID live phase-hop experiment ==="
Write-Host "Profile   : $Profile"
Write-Host "Reader    : $Reader"
Write-Host "Antennas  : $Antennas"
Write-Host "Seconds   : $Seconds"
Write-Host "Label     : $Label"
Write-Host "Criterion : $Criterion rad"
Write-Host ""

$logStamp = Get-Date -Format "yyyyMMdd_HHmmss"
$collectorOut = Join-Path $outFull ("collector_{0}.out.log" -f $logStamp)
$collectorErr = Join-Path $outFull ("collector_{0}.err.log" -f $logStamp)

$collector = $null
try {
    $collector = Start-Process -FilePath $exePath `
        -ArgumentList $collectorArgs `
        -WorkingDirectory $PSScriptRoot `
        -RedirectStandardOutput $collectorOut `
        -RedirectStandardError $collectorErr `
        -PassThru `
        -WindowStyle Hidden

    $rawFile = $null
    $deadline = (Get-Date).AddSeconds(15)
    while ((Get-Date) -lt $deadline) {
        $rawFile = Get-ChildItem -LiteralPath $outFull -Filter "legacy_tags_*.tsv" -File |
            Where-Object { $_.LastWriteTime -ge $before -and $_.Name -notlike "*_phasehop.tsv" } |
            Sort-Object LastWriteTime -Descending |
            Select-Object -First 1
        if ($rawFile) { break }
        Start-Sleep -Milliseconds 250
    }

    if (-not $rawFile) {
        if ($collector) { $collector.Refresh() }
        $exitText = if ($collector -and $collector.HasExited) { " ExitCode=$($collector.ExitCode)." } else { "" }
        if ($collector -and (-not $collector.HasExited)) { Stop-Process -Id $collector.Id -Force }
        throw "Collector did not create a raw TSV within 15 seconds.$exitText`n$(Get-LogTail @($collectorOut, $collectorErr))"
    }

    $processed = Join-Path $rawFile.DirectoryName ($rawFile.BaseName + "_phasehop.tsv")
    $summary = Join-Path $rawFile.DirectoryName ($rawFile.BaseName + "_phasehop_summary.tsv")

    Write-Host "Raw TSV       : $($rawFile.FullName)"
    Write-Host "Processed TSV : $processed"
    Write-Host "Summary TSV   : $summary"
    Write-Host ""
    Write-Host "Close the plot window after the experiment to finish."

    python (Join-Path $PSScriptRoot "rfid_live_process.py") `
        --file $rawFile.FullName `
        --output $processed `
        --summary $summary `
        --criterion $Criterion `
        --window $Window

    if ($LASTEXITCODE -ne 0) {
        throw "rfid_live_process.py failed with exit code $LASTEXITCODE."
    }

    if (-not $collector.HasExited) {
        Wait-Process -Id $collector.Id
    }
    $collector.Refresh()
    if ($collector.ExitCode -ne 0) {
        throw "Collector failed with exit code $($collector.ExitCode).`n$(Get-LogTail @($collectorOut, $collectorErr))"
    }

    Write-Host ""
    Write-Host "=== Finished ==="
    Write-Host "Raw TSV       : $($rawFile.FullName)"
    Write-Host "Processed TSV : $processed"
    Write-Host "Summary TSV   : $summary"
}
finally {
    if ($collector -and (-not $collector.HasExited)) {
        Write-Host "=== Cleaning up collector process (PID $($collector.Id)) ===" -ForegroundColor Yellow
        Stop-Process -Id $collector.Id -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 300
        # Double-check: force kill again if still alive
        if (-not $collector.HasExited) {
            Stop-Process -Id $collector.Id -Force -ErrorAction SilentlyContinue
        }
        Write-Host "  Collector stopped." -ForegroundColor Green
    }
    Remove-Item -LiteralPath $collectorOut, $collectorErr -ErrorAction SilentlyContinue
}
