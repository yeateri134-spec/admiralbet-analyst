param([string]$Installer, [string]$NodeModules)
$ErrorActionPreference = "Stop"
$AppId = "com.admiralbetanalyst.desktop"; $DataDir = Join-Path $env:APPDATA $AppId; $ProfileDir = Join-Path $env:LOCALAPPDATA $AppId
$LogFile = Join-Path $DataDir "logs\desktop.log"; $DbFile = Join-Path $DataDir "analyst.sqlite3"
$Results = [System.Collections.Generic.List[object]]::new()
. "$PWD\desktop\scripts\windows-qa-lib.ps1"
Install $Installer; $env:NODE_PATH = $NodeModules
$end = (Get-Date).AddMinutes(8)
for ($r = 1; (Get-Date) -lt $end; $r++) {
  $a = Start-App -Cdp 6>$null
  & node diag\app.cjs $r $DataDir | Out-Host
  $c = Close-App $a; [void](Wait-NoBackend 15)
  $j = Join-Path $DataDir "logs\backend.jsonl"
  if (Test-Path $j) { Get-Content $j | Select-String '"(WARNING|ERROR|CRITICAL)"' | Select-Object -Last 5 | ForEach-Object { Write-Host "  log $($_.Line.Substring(0, [Math]::Min(600, $_.Line.Length)))" } }
  Get-Process explorer -ErrorAction SilentlyContinue | Out-Null
  Start-Sleep 1; Remove-Item $DataDir -Recurse -Force -ErrorAction SilentlyContinue
}
exit 0
