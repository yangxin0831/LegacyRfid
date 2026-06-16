<#
  diag.ps1 - LegacyRfid one-shot auto-diagnosis.

  Runs through the whole chain and tells you where it breaks:
    1) network reachable (TCP 5084)
    2) reader connects
    3) reader health (temperature, stuck session)
    4) which antenna ports physically have an antenna
    5) a few-second live READ TEST, counting tags actually seen
  Then prints a plain verdict on where the problem is.

  Usage (or just double-click 诊断.bat):
    powershell -ExecutionPolicy Bypass -File diag.ps1
    powershell -ExecutionPolicy Bypass -File diag.ps1 -Reader 192.168.1.27
    powershell -ExecutionPolicy Bypass -File diag.ps1 -Reset     # only clear a stuck session
    powershell -ExecutionPolicy Bypass -File diag.ps1 -Seconds 6 # longer read test
#>
param(
    [string]$Reader = "192.168.1.27",
    [switch]$Reset,
    [int]$Seconds = 4
)

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$lib = Join-Path $here "lib"

function Line($t, $c = "Gray") { Write-Host $t -ForegroundColor $c }
function Test-Port($h, $p, $ms) {
    $c = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $c.BeginConnect($h, $p, $null, $null)
        if ($iar.AsyncWaitHandle.WaitOne($ms)) { $c.EndConnect($iar); return $true }
        return $false
    } catch { return $false } finally { $c.Close() }
}

Line "==================== LegacyRfid 自动诊断 ====================" "Cyan"
Line ("目标读写器: {0}" -f $Reader)
Line ""

# --- 1) Network ---------------------------------------------------------
Line "[1/5] 网络连通 (TCP 5084) ..." "Cyan"
if (-not (Test-Port $Reader 5084 2500)) {
    Line "  ✗ 连不上 $Reader:5084" "Red"
    Line ""
    Line "=== 结论：网络这一环就断了 ===" "Red"
    Line "  - 检查网线 / 读写器电源指示灯" "Yellow"
    Line "  - 确认电脑和读写器在同一网段，IP 是否就是 $Reader" "Yellow"
    Line "  - ping $Reader 试试" "Yellow"
    return
}
Line "  ✓ 端口可达" "Green"

# --- load SDK + connect -------------------------------------------------
[void][Reflection.Assembly]::LoadFrom((Join-Path $lib "LLRP.dll"))
[void][Reflection.Assembly]::LoadFrom((Join-Path $lib "LLRP.Impinj.dll"))
[void][Reflection.Assembly]::LoadFrom((Join-Path $lib "Impinj.OctaneSdk.dll"))
$rdr = New-Object Impinj.OctaneSdk.ImpinjReader

$connectedPorts = @()
try {
    Line ""
    Line "[2/5] 连接读写器 ..." "Cyan"
    $rdr.Connect($Reader)
    Line "  ✓ 已连接" "Green"

    if ($Reset) {
        try { $rdr.Stop() } catch {}
        Line "  ✓ 已清掉残留读取会话，读写器空闲" "Green"
        return
    }

    $fs = $rdr.QueryFeatureSet()
    $st = $rdr.QueryStatus()

    Line ""
    Line "[3/5] 读写器健康 ..." "Cyan"
    Line ("  型号 {0} | 固件 {1} | 端口数 {2} | 温度 {3}C" -f $fs.ModelName, $fs.FirmwareVersion, $fs.AntennaCount, $st.TemperatureInCelsius)
    Line ("  区域 标准={0} | 跳频区={1}  (跳频区=美版FCC，必须跳频；非跳频区=港版/国标，可定频)" -f $fs.CommunicationsStandard, $fs.IsHoppingRegion)
    if ($st.IsSingulating) {
        Line "  ! 检测到残留读取会话 (上次被强杀)，自动清除..." "Yellow"
        try { $rdr.Stop() } catch {}
        $st = $rdr.QueryStatus()
        Line "  ✓ 已清除" "Green"
    } else {
        Line "  ✓ 无残留会话" "Green"
    }

    Line ""
    Line "[4/5] 天线端口 ..." "Cyan"
    Line ("  {0,-5} {1,-11} {2}" -f "端口", "接了天线", "状态")
    foreach ($a in $st.Antennas) {
        if ($a.IsConnected) { $connectedPorts += [int]$a.PortNumber }
        $c = if ($a.IsConnected) { "Green" } else { "DarkGray" }
        Line ("  {0,-5} {1,-11} {2}" -f $a.PortNumber, $a.IsConnected, $a.State) $c
    }
    if ($connectedPorts.Count -eq 0) {
        Line "  ✗ 没有任何端口检测到天线" "Red"
    } else {
        Line ("  ✓ 接了天线的端口: {0}" -f ($connectedPorts -join ",")) "Green"
    }
}
catch {
    Line ("  ✗ 失败: {0}" -f $_.Exception.Message) "Red"
    Line ""
    Line "=== 结论：连接/查询出错 ===" "Red"
    Line "  - 若提示已被占用：还有 LegacyRfid 在跑，先停掉再诊断" "Yellow"
    return
}
finally {
    try { $rdr.Disconnect() } catch {}
}

if ($connectedPorts.Count -eq 0) {
    Line ""
    Line "=== 结论：天线没接 ===" "Red"
    Line "  把天线插到读写器的 RP-TNC 口（拧紧），再重跑诊断。" "Yellow"
    return
}

# --- 5) live read test (via the collector exe) --------------------------
$port = $connectedPorts[0]
$exe = Join-Path $here "bin\Release\LegacyRfid.exe"
Line ""
Line ("[5/5] 实读测试: 端口 {0}，{1} 秒（请把标签放到该天线前 10-30cm）..." -f $port, $Seconds) "Cyan"
if (-not (Test-Path $exe)) {
    Line "  ! 未找到 bin\Release\LegacyRfid.exe，先运行: dotnet build -c Release" "Yellow"
    return
}

$tmp = Join-Path $here "_diag_tmp"
if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
& $exe --reader $Reader --antennas $port --seconds $Seconds --no-prompt --output-dir $tmp | Out-Null

$tsv = Get-ChildItem (Join-Path $tmp "legacy_tags_*.tsv") -ErrorAction SilentlyContinue | Select-Object -First 1
$reads = 0
$epcs = @()
if ($tsv) {
    $rows = @(Get-Content $tsv.FullName | Select-Object -Skip 1)
    $reads = $rows.Count
    $epcs = $rows | ForEach-Object { ($_ -split "`t")[5] } | Sort-Object -Unique
}
if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }

Line ("  读到 {0} 条，{1} 个不同标签" -f $reads, $epcs.Count)
Line ""
if ($reads -gt 0) {
    Line "=== 结论：一切正常 ✓ ===" "Green"
    Line ("  端口 {0} 在 {1} 秒内读到 {2} 条、{3} 个标签：" -f $port, $Seconds, $reads, $epcs.Count) "Green"
    foreach ($e in $epcs) { Line ("    $e") "Green" }
    Line "  直接用: dotnet run -c Release -- --antennas $port --label <名字>" "Gray"
} else {
    Line "=== 结论：链路通、天线在，但没读到标签 ===" "Red"
    Line "  问题在标签/摆位这一环，挨个排查：" "Yellow"
    Line ("  - 标签确实放在端口 {0} 的天线正前方 10-30cm 了吗" -f $port) "Yellow"
    Line "  - 标签是否支持国标 920-925MHz（默认 924.375）；换标签或换 --frequency 试" "Yellow"
    Line "  - 标签是不是贴在金属/水上（会失效），换个角度/位置" "Yellow"
    Line "  - 别把 --tx-power 调太低（默认就是最大，别动）" "Yellow"
}
