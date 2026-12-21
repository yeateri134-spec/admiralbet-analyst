<#
.SYNOPSIS
  Does on a clean Windows machine what a user does with AdmiralBet Analyst, by clicking (CI runner or a spare PC).

.DESCRIPTION
  windows-qa.ps1 tests the silent installer and the upgrade. This script covers the rest of the manual checklist:
    1. WebView2 is removed first, so the installer must bring it (only with -RemoveWebView2; never on your own PC);
    2. the Windows warning for a downloaded, unsigned installer;
    3. the installer wizard, clicked page by page;
    4. start through the Start menu shortcut, then user-walk.cjs: Settings, self-test, Windows Credential Manager,
       backup / verify / restore, budget, full analysis;
    5. the "Analysis finished" notification: seen on the screen and present in the Windows notification history;
    6. the data folder opened in Explorer; a second start only brings the first window back;
    7. close, restart, End task; the budget survives;
    8. the uninstaller, clicked, with "delete app data" left unticked; data kept; reinstall finds it again.
  Every check is PASS / FAIL / NOT RUN (with the reason). Refuses to run if the app or its data already exists.

.EXAMPLE
  pwsh -File windows-user-test.ps1 -Installer ".\AdmiralBet Analyst_0.3.0_x64-setup.exe" -ExpectedVersion 0.3.0 `
    -NodeModules C:\aba-qa\node_modules
#>
param(
  [Parameter(Mandatory = $true)] [string]$Installer,
  [Parameter(Mandatory = $true)] [string]$ExpectedVersion,
  [Parameter(Mandatory = $true)] [string]$NodeModules,
  [string]$OutDir = "user-test-evidence",
  [switch]$RemoveWebView2
)
$ErrorActionPreference = "Stop"
$AppId = "com.admiralbetanalyst.desktop"
$DataDir = Join-Path $env:APPDATA $AppId
$ProfileDir = Join-Path $env:LOCALAPPDATA $AppId
$LogFile = Join-Path $DataDir "logs\desktop.log"
$DbFile = Join-Path $DataDir "analyst.sqlite3"
$Budget = 137
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutDir = (Resolve-Path $OutDir).Path
$Installer = (Resolve-Path $Installer).Path
$Results = [System.Collections.Generic.List[object]]::new()
. (Join-Path $PSScriptRoot "windows-qa-lib.ps1")

Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Windows.Forms, System.Drawing
Add-Type -Namespace Qa -Name Win -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool ShowWindowAsync(System.IntPtr h, int n);
[DllImport("user32.dll")] public static extern bool IsIconic(System.IntPtr h);
'@
$AE = [System.Windows.Automation.AutomationElement]
$Scope = [System.Windows.Automation.TreeScope]
$All = [System.Windows.Automation.Condition]::TrueCondition

function Get-TopWindows { @($AE::RootElement.FindAll($Scope::Children, $All)) }
function Get-Names($el) {
  @($el.FindAll($Scope::Descendants, $All) | ForEach-Object { try { $_.Current.Name } catch { } } | Where-Object { $_ } | Select-Object -Unique)
}
function Save-Screen([string]$Name) {
  try {
    $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
    $g = [System.Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
    $bmp.Save((Join-Path $OutDir "$Name.png")); $g.Dispose(); $bmp.Dispose()
  } catch { Write-Host "screenshot ${Name}: $($_.Exception.Message)" }
}
function Get-WebView2Version {
  $guid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
  foreach ($k in "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\$guid", "HKLM:\SOFTWARE\Microsoft\EdgeUpdate\Clients\$guid",
                 "HKCU:\Software\Microsoft\EdgeUpdate\Clients\$guid") {
    $v = (Get-ItemProperty $k -ErrorAction SilentlyContinue).pv
    if ($v -and $v -ne "0.0.0.0") { return $v }
  }
  return $null
}
function Invoke-Wizard([string]$Title, [string]$Name, [int]$TimeoutS = 420) {
  # clicks the default button (Next / Install / Finish / Uninstall / Close; dialog control 1) on every page
  $pages = @(); $last = ""; $boxes = @{}; $opened = $false
  $end = (Get-Date).AddSeconds($TimeoutS)
  while ((Get-Date) -lt $end) {
    Start-Sleep -Milliseconds 700
    $w = Get-TopWindows | Where-Object { try { $_.Current.ClassName -eq "#32770" -and $_.Current.Name -like $Title } catch { $false } } | Select-Object -First 1
    if (-not $w) { if ($opened) { Start-Sleep 2; return [pscustomobject]@{ Done = $true; Pages = $pages; Boxes = $boxes } } else { continue } }
    $opened = $true
    try {
      $els = @($w.FindAll($Scope::Descendants, $All))
      foreach ($c in ($els | Where-Object { $_.Current.ControlType.ProgrammaticName -eq "ControlType.CheckBox" -and -not $_.Current.IsOffscreen })) {
        $tp = $c.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern)
        if (-not $boxes.ContainsKey($c.Current.Name)) { $boxes[$c.Current.Name] = [string]$tp.Current.ToggleState }
        # do not start the app from the last page: it is started from the Start menu below
        if ($c.Current.Name -like "*Run*" -and [string]$tp.Current.ToggleState -eq "On") { $tp.Toggle() }
      }
      $btn = $els | Where-Object { $_.Current.AutomationId -eq "1" -and $_.Current.ControlType.ProgrammaticName -eq "ControlType.Button" } | Select-Object -First 1
      if (-not $btn -or -not $btn.Current.IsEnabled) { continue }
      $text = ($els | Where-Object { $_.Current.ControlType.ProgrammaticName -eq "ControlType.Text" -and -not $_.Current.IsOffscreen } |
        ForEach-Object { $_.Current.Name } | Where-Object { $_ } | Select-Object -First 2) -join " / "
      $page = "$text [$($btn.Current.Name)]"
      if ($page -ne $last) { $pages += $page; $last = $page; Write-Host "  ${Name}: $page"; Save-Screen "$Name-$($pages.Count)" }
      $btn.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    } catch { Write-Host "  ${Name}: $($_.Exception.Message)" }
  }
  return [pscustomobject]@{ Done = $false; Pages = $pages; Boxes = $boxes }
}
function Run-Walk([string]$Mode) {
  $env:NODE_PATH = $NodeModules
  & node (Join-Path $PSScriptRoot "user-walk.cjs") $Mode $OutDir $ExpectedVersion $DataDir $ProfileDir $Budget | Out-Host
  $f = Join-Path $OutDir "user-$Mode.json"
  if (-not (Test-Path $f)) { Record "user walk ($Mode)" "FAIL" "no result file"; return }
  foreach ($c in (Get-Content $f -Raw | ConvertFrom-Json).checks) { Assert $c.name $c.ok $c.detail }
}

try {
  $os = Get-CimInstance Win32_OperatingSystem
  Write-Host "$($os.Caption) $($os.Version); session $((Get-Process -Id $PID).SessionId), interactive $([Environment]::UserInteractive), explorer $([bool](Get-Process explorer -ErrorAction SilentlyContinue))"
  if ((Get-UninstallEntry) -or (Test-Path $DataDir)) { throw "the app or its data already exists on this machine; nothing was changed" }

  # ------------------------------------------------------------------ 1. machine without WebView2
  $before = Get-WebView2Version
  if (-not $before) { Record "machine has no WebView2 before the installation" "PASS" }
  elseif (-not $RemoveWebView2) { Record "installer brings WebView2" "NOT RUN" "WebView2 $before is already installed (-RemoveWebView2 not given)" }
  else {
    $setup = Get-ChildItem "${env:ProgramFiles(x86)}\Microsoft\EdgeWebView\Application\*\Installer\setup.exe" -ErrorAction SilentlyContinue | Select-Object -Last 1
    if ($setup) {
      $p = Start-Process $setup.FullName -ArgumentList "--uninstall --msedgewebview --system-level --force-uninstall --verbose-logging" -PassThru -Wait
      Write-Host "WebView2 $before uninstaller exit code $($p.ExitCode)"
      Start-Sleep 3
    }
    $now = Get-WebView2Version
    if ($now) { Record "installer brings WebView2" "NOT RUN" "WebView2 $now could not be removed from this machine" }
    else { Record "WebView2 removed before the installation" "PASS" "was $before" }
  }
  $needsWebView = -not (Get-WebView2Version)

  # ------------------------------------------------------------------ 2. warning for a downloaded installer
  $sig = Get-AuthenticodeSignature $Installer
  Write-Host "installer signature: $($sig.Status)"
  $dl = Join-Path $OutDir "downloaded-setup.exe"
  Copy-Item $Installer $dl
  Set-Content -Path $dl -Stream Zone.Identifier -Value "[ZoneTransfer]`r`nZoneId=3`r`nHostUrl=https://github.com/"
  $ss = (Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer" -ErrorAction SilentlyContinue).SmartScreenEnabled
  $pol = (Get-ItemProperty "HKLM:\SOFTWARE\Policies\Microsoft\Windows\System" -ErrorAction SilentlyContinue).EnableSmartScreen
  $known = @(Get-TopWindows | ForEach-Object { try { $_.Current.NativeWindowHandle } catch { } })
  Start-Process cmd.exe -ArgumentList "/c start `"`" `"$dl`"" -WindowStyle Hidden
  $warning = ""; $fresh = @()
  for ($i = 0; $i -lt 40 -and -not $warning; $i++) {
    Start-Sleep -Milliseconds 700
    foreach ($w in Get-TopWindows) {
      try {
        if ($known -contains $w.Current.NativeWindowHandle) { continue }
        $n = "$($w.Current.Name) | $((Get-Names $w | Select-Object -First 8) -join ' | ')"
        $fresh += $n
        if ($n -match "Windows protected your PC|SmartScreen|Security Warning|verify the publisher|Unknown publisher") { $warning = $n }
      } catch { }
    }
    if ($fresh | Where-Object { $_ -like "AdmiralBet Analyst*Setup*" }) { break }
  }
  Save-Screen "download-warning"
  Get-Process -Name "downloaded-setup" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
  Get-Process -Name "smartscreen" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
  Get-Process -Name "cmd" -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle -like "*downloaded-setup*" } | Stop-Process -Force -ErrorAction SilentlyContinue
  if ($warning) { Record "Windows warns about the downloaded unsigned installer" "PASS" $warning.Substring(0, [Math]::Min(300, $warning.Length)) }
  else { Record "Windows warns about the downloaded unsigned installer" "NOT RUN" "this machine shows no warning (SmartScreenEnabled='$ss', policy='$pol'); new windows: $(($fresh | Select-Object -Unique -First 4) -join ' ## ')" }

  # ------------------------------------------------------------------ 3. installer wizard
  Start-Process -FilePath $Installer
  $wz = Invoke-Wizard "AdmiralBet Analyst*Setup*" "install"
  $entry = Get-UninstallEntry
  Assert "installer wizard clicked through to the end" ($wz.Done -and $entry.DisplayVersion -eq $ExpectedVersion) "$($wz.Pages.Count) pages, version $($entry.DisplayVersion)"
  if ($needsWebView) {
    $after = Get-WebView2Version
    Assert "the installer brought WebView2 to a machine without it" ([bool]$after) "WebView2 $after"
  }
  $lnk = Get-ChildItem "$env:APPDATA\Microsoft\Windows\Start Menu\Programs", "$env:ProgramData\Microsoft\Windows\Start Menu\Programs" -Recurse -Filter "AdmiralBet Analyst.lnk" -ErrorAction SilentlyContinue | Select-Object -First 1
  Assert "Start menu shortcut exists" ([bool]$lnk)

  # ------------------------------------------------------------------ 4. the walk, 5. notification, 6. Explorer
  $a = Start-App -Cdp -Shortcut $lnk.FullName
  Assert "the app starts from the Start menu" $a.Healthy "port $($a.Port)"
  if (-not $a.Healthy) { throw "app did not become healthy" }
  $stop = Join-Path $OutDir "stop-watch"; $toastJson = Join-Path $OutDir "toast.json"
  $watch = Start-Process powershell.exe -PassThru -WindowStyle Hidden -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
    "`"$(Join-Path $PSScriptRoot 'windows-toast-watch.ps1')`"", "-AppId", $AppId, "-Text", "`"Analysis finished`"", "-Out", "`"$toastJson`"", "-StopFile", "`"$stop`"")
  Run-Walk "walk"
  Save-Screen "after-analysis"
  New-Item -ItemType File -Force $stop | Out-Null
  if (-not $watch.WaitForExit(60000)) { $watch.Kill() }
  if (Test-Path $toastJson) {
    $t = Get-Content $toastJson -Raw | ConvertFrom-Json
    Write-Host "toast watcher: setting=$($t.setting) error=$($t.error)"
    Write-Host "  windows seen: $(($t.otherWindows | Select-Object -First 25) -join ' ## ')"
    Assert "Windows received the notification (notification history)" (@($t.history | Where-Object { $_ -like "*Analysis finished*" }).Count -gt 0) (($t.history | Select-Object -First 3) -join " ## ")
    Assert "the notification appeared on the screen" $t.onScreen "$($t.screenText)"
  } else { Record "Windows notification" "FAIL" "the watcher wrote no result" }
  $folders = @((New-Object -ComObject Shell.Application).Windows() | ForEach-Object { try { $_.LocationURL } catch { } })
  Assert "Open data folder opened the folder in Explorer" (@($folders | Where-Object { $_ -like "*$AppId*" }).Count -gt 0) ($folders -join ", ")

  $main = @(Get-AppProcess)
  $h = $main[0].MainWindowHandle
  [void][Qa.Win]::ShowWindowAsync($h, 6); Start-Sleep 2
  $wasMin = [Qa.Win]::IsIconic($h)
  $nBackend = @(Get-Process aba-backend -ErrorAction SilentlyContinue).Count
  Start-Process -FilePath $lnk.FullName; Start-Sleep 8
  $n = @(Get-AppProcess).Count; $nb = @(Get-Process aba-backend -ErrorAction SilentlyContinue).Count
  Assert "a second start only brings the first window back" ($n -eq 1 -and $nb -eq $nBackend -and $wasMin -and -not [Qa.Win]::IsIconic($h)) "app processes $n, backends $nb (before $nBackend), minimised before $wasMin, after $([Qa.Win]::IsIconic($h))"

  # ------------------------------------------------------------------ 7. close, restart, End task
  $a.Proc = $main[0]
  $c = Close-App $a
  Assert "closing the window ends the app and its backend" ($c.Exited -and (Wait-NoBackend 15)) $c.How
  $a = Start-App -Cdp
  Assert "restart after closing" $a.Healthy
  Run-Walk "budget"
  Stop-Process -Id $a.Proc.Id -Force
  Assert "End task: the backend goes away by itself" (Wait-NoBackend 20)

  # ------------------------------------------------------------------ 8. uninstall by clicking, reinstall
  $dir = Get-InstallDir
  Start-Process -FilePath ((Get-UninstallEntry).UninstallString -replace '"', '')
  $wz = Invoke-Wizard "AdmiralBet Analyst*Uninstall*" "uninstall" 240
  Assert "uninstaller wizard clicked through; program removed" ($wz.Done -and (Wait-Uninstalled $dir 60)) "$($wz.Pages.Count) pages"
  $del = @($wz.Boxes.Keys | Where-Object { $_ -match "data" })
  Assert "deleting app data is offered and off by default" ($del.Count -eq 1 -and $wz.Boxes[$del[0]] -eq "Off") (($wz.Boxes.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ", ")
  Assert "the user's database is still there" (Test-Path $DbFile)
  [void](Install $Installer)
  $a = Start-App -Cdp
  Assert "reinstalled app starts" $a.Healthy
  Run-Walk "budget"
  $c = Close-App $a
  Assert "final close clean" ($c.Exited -and (Wait-NoBackend 15)) $c.How
}
catch {
  Record "user test script" "FAIL" "$($_.Exception.Message) $($_.InvocationInfo.PositionMessage -replace '\s+', ' ')"
  Save-Screen "script-failure"
}
finally {
  Remove-Item (Join-Path $OutDir "downloaded-setup.exe") -Force -ErrorAction SilentlyContinue
  $Results | ConvertTo-Json -Depth 4 | Set-Content (Join-Path $OutDir "windows-user-test.json") -Encoding utf8
}
$count = { param($s) @($Results | Where-Object { $_.status -eq $s }).Count }
$pass = & $count "PASS"; $fail = & $count "FAIL"; $not = & $count "NOT RUN"
Write-Host "USER TEST RESULT: $pass passed, $fail failed, $not not run"
exit ([int]($fail -gt 0))
