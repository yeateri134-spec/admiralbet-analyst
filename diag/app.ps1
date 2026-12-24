param([string]$Installer, [string]$NodeModules, [string]$Backend)
$ErrorActionPreference = "Stop"
$AppId = "com.admiralbetanalyst.desktop"; $DataDir = Join-Path $env:APPDATA $AppId; $ProfileDir = Join-Path $env:LOCALAPPDATA $AppId
$LogFile = Join-Path $DataDir "logs\desktop.log"; $DbFile = Join-Path $DataDir "analyst.sqlite3"
$Results = [System.Collections.Generic.List[object]]::new()
. "$PWD\desktop\scripts\windows-qa-lib.ps1"
Install $Installer; $env:NODE_PATH = $NodeModules
$old = Get-ChildItem (Get-AppExe).DirectoryName -Recurse -Filter aba-backend.exe | Select-Object -First 1
Write-Host "DIAG replacing $($old.DirectoryName)"; Copy-Item "$Backend\*" $old.DirectoryName -Recurse -Force
$end = (Get-Date).AddMinutes(9)
for ($r = 1; (Get-Date) -lt $end; $r++) {
  $a = Start-App -Cdp 6>$null
  $b = Get-Process aba-backend -ErrorAction SilentlyContinue | Sort-Object StartTime | Select-Object -Last 1
  $ms = if ($b) { [DateTimeOffset]::new($b.StartTime).ToUnixTimeMilliseconds() } else { [DateTimeOffset]::Now.ToUnixTimeMilliseconds() - 6000 }
  & node diag\app.cjs $r $DataDir $ms | ForEach-Object { "DIAG $_" } | Out-Host
  $f = Join-Path $DataDir "logs\diag.txt"
  if ((Test-Path $f) -and (Get-Item $f).Length -gt 0) { Get-Content $f | Where-Object { $_ -notmatch "uvicorn|starlette|asyncio|site-packages" } | Select-Object -First 120 | ForEach-Object { "DIAG    $_" } | Out-Host
    Get-Content (Join-Path $DataDir "logs\backend.jsonl") | Select-Object -Last 12 | ForEach-Object { "DIAG    log $($_.Substring(0, [Math]::Min(400, $_.Length)))" } | Out-Host }
  $c = Close-App $a; [void](Wait-NoBackend 15)
  $j = Join-Path $DataDir "logs\backend.jsonl"
  if (Test-Path $j) { Get-Content $j | Select-String '"(WARNING|ERROR|CRITICAL)"' | Select-Object -Last 5 | ForEach-Object { Write-Host "  log $($_.Line.Substring(0, [Math]::Min(600, $_.Line.Length)))" } }
  Get-Process explorer -ErrorAction SilentlyContinue | Out-Null
  Start-Sleep 1; Remove-Item $DataDir -Recurse -Force -ErrorAction SilentlyContinue
}
exit 0
