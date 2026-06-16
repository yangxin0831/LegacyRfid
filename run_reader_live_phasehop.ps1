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

if (-not (Test-Path -LiteralPath "bin\Release\LegacyRfid.exe")) {
    dotnet build -c Release --nologo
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

$collector = Start-Process -FilePath (Join-Path $PSScriptRoot "bin\Release\LegacyRfid.exe") `
    -ArgumentList $collectorArgs `
    -WorkingDirectory $PSScriptRoot `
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
    if (-not $collector.HasExited) { Stop-Process -Id $collector.Id -Force }
    throw "Collector did not create a raw TSV within 15 seconds."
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

if (-not $collector.HasExited) {
    Wait-Process -Id $collector.Id
}

Write-Host ""
Write-Host "=== Finished ==="
Write-Host "Raw TSV       : $($rawFile.FullName)"
Write-Host "Processed TSV : $processed"
Write-Host "Summary TSV   : $summary"
