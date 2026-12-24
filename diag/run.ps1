$env:PYTHONPATH = "$PWD\backend"; $env:PYTHONUTF8 = "1"
$t = "$env:RUNNER_TEMP\d"; New-Item -ItemType Directory -Force $t | Out-Null
Write-Host "Defender real-time: $((Get-MpComputerStatus).RealTimeProtectionEnabled)"
$srv = @(); $cl = @()
foreach ($r in 1..3) {
  $srv = @(); $cl = @()
  foreach ($i in 1..4) {
    $d = "$t\r$r-$i"; New-Item -ItemType Directory -Force $d | Out-Null
    $env:ABA_DATA_DIR = $d; $env:ABA_DB_PATH = "$d\a.sqlite3"
    $srv += Start-Process python -ArgumentList "-m","uvicorn","app.api.main:app","--port","81$r$i","--log-level","warning" -PassThru -NoNewWindow -RedirectStandardOutput "$d\out.log" -RedirectStandardError "$d\err.log"
  }
  foreach ($i in 1..4) { foreach ($k in 1..60) { try { [void](Invoke-RestMethod "http://127.0.0.1:81$r$i/api/health"); break } catch { Start-Sleep 1 } }
    $cl += Start-Process python -ArgumentList "diag\live.py","http://127.0.0.1:81$r$i" -PassThru -NoNewWindow -RedirectStandardOutput "$t\r$r-$i.txt" -RedirectStandardError "$t\r$r-$i.err" }
  $cl | Wait-Process -Timeout 200 -ErrorAction SilentlyContinue
  $srv | Stop-Process -Force -ErrorAction SilentlyContinue
  foreach ($i in 1..4) { Write-Host "===== round $r app $i"; Get-Content "$t\r$r-$i.txt","$t\r$r-$i.err" | Select-Object -First 15; Get-Content "$t\r$r-$i\err.log" | Select-Object -Last 45 }
}
foreach ($m in "single","tx") { Write-Host "===== stress $m"; python diag\stress.py $m 25 $t }
exit 0
