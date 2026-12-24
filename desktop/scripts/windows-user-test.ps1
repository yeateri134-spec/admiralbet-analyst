<#
.SYNOPSIS
  Does on a clean Windows machine what a user does with AdmiralBet Analyst, by clicking (CI runner or a spare PC).

.DESCRIPTION
  windows-qa.ps1 tests the silent installer and the upgrade. This script covers the rest of the manual checklist:
    1. WebView2 is removed first, so the installer must bring it (only with -DisposableMachine; never on your own PC);
    2. the Windows warning for a downloaded, unsigned installer (-DisposableMachine turns SmartScreen on if it is off);
    3. the installer wizard, clicked page by page;
    4. start through the Start menu shortcut, then user-walk.cjs: Settings, self-test, Windows Credential Manager,
       backup / verify / restore, budget, full analysis, background runs turned on;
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
  [switch]$DisposableMachine        # may remove WebView2 and turn SmartScreen on: only for a machine that is thrown away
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
# The NSIS wizard is a classic Win32 dialog: PowerShell 7's UI Automation does not report its button types and ids,
# so the wizard is read and clicked through plain window messages.
Add-Type -TypeDefinition @'
using System; using System.Collections.Generic; using System.Runtime.InteropServices; using System.Text;
namespace Qa {
  public class Ctl { public IntPtr H; public string Class; public string Text; public int Id; public bool Visible; public bool Enabled; public int Kind; }
  public static class Win {
    delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc p, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr h, EnumProc p, IntPtr l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassNameW(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsWindowEnabled(IntPtr h);
    [DllImport("user32.dll")] static extern int GetDlgCtrlID(IntPtr h);
    [DllImport("user32.dll")] static extern int GetWindowLongW(IntPtr h, int i);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, EntryPoint = "SendMessageTimeoutW")]
    static extern IntPtr SendText(IntPtr h, uint m, IntPtr w, StringBuilder l, uint f, uint ms, out IntPtr r);
    [DllImport("user32.dll", EntryPoint = "SendMessageTimeoutW")]
    static extern IntPtr Send(IntPtr h, uint m, IntPtr w, IntPtr l, uint f, uint ms, out IntPtr r);
    [DllImport("user32.dll")] static extern bool PostMessageW(IntPtr h, uint m, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr h, int n);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
    static Ctl Read(IntPtr h) {
      var c = new StringBuilder(256); GetClassNameW(h, c, 256);
      var t = new StringBuilder(1024); IntPtr r; SendText(h, 0x000D, (IntPtr)1024, t, 2, 1000, out r);   // WM_GETTEXT
      return new Ctl { H = h, Class = c.ToString(), Text = t.ToString(), Id = GetDlgCtrlID(h), Visible = IsWindowVisible(h),
                       Enabled = IsWindowEnabled(h), Kind = GetWindowLongW(h, -16) & 0xF };
    }
    public static List<Ctl> Dialogs() {
      var l = new List<Ctl>();
      EnumWindows((h, _) => { if (IsWindowVisible(h)) { var c = Read(h); if (c.Class == "#32770") l.Add(c); } return true; }, IntPtr.Zero);
      return l;
    }
    public static List<Ctl> Controls(IntPtr dialog) {
      var l = new List<Ctl>(); EnumChildWindows(dialog, (h, _) => { l.Add(Read(h)); return true; }, IntPtr.Zero); return l;
    }
    public static bool Checked(IntPtr box) { IntPtr r; Send(box, 0x00F0, IntPtr.Zero, IntPtr.Zero, 2, 2000, out r); return r == (IntPtr)1; }
    public static void Click(IntPtr button) { PostMessageW(button, 0x00F5, IntPtr.Zero, IntPtr.Zero); }                // BM_CLICK
    public static void Close(IntPtr window) { PostMessageW(window, 0x0010, IntPtr.Zero, IntPtr.Zero); }                // WM_CLOSE
    public static void Command(IntPtr dialog, IntPtr button) { PostMessageW(dialog, 0x0111, (IntPtr)1, button); }     // WM_COMMAND, id 1
  }
}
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
function Get-Wizard([string]$Title) { [Qa.Win]::Dialogs() | Where-Object { $_.Text -like $Title } | Select-Object -First 1 }
function Read-Page($controls) {
  $button = $controls | Where-Object { $_.Id -eq 1 -and $_.Class -eq "Button" } | Select-Object -First 1
  $text = @($controls | Where-Object { $_.Class -eq "Static" -and $_.Visible -and $_.Text.Trim() -and $_.Text -notlike "Nullsoft Install System*" } | ForEach-Object { $_.Text.Trim() -replace '\s+', ' ' }) |
    Select-Object -First 2
  [pscustomobject]@{ Button = $button; Label = "$(($text -join ' / ')) [$($button.Text)]" }
}
function Show-Dialogs {
  foreach ($d in [Qa.Win]::Dialogs()) {
    Write-Host "  dialog '$($d.Text)'"
    [Qa.Win]::Controls($d.H) | ForEach-Object { Write-Host "    id=$($_.Id) class=$($_.Class) kind=$($_.Kind) visible=$($_.Visible) enabled=$($_.Enabled) '$($_.Text)'" }
  }
}
function Invoke-Wizard([string]$Title, [string]$Name, [int]$TimeoutS = 420) {
  # clicks the default button (Next / Install / Finish / Uninstall / Close; dialog control 1) on every page
  $pages = @(); $boxes = @{}; $clicked = ""; $clickedAt = Get-Date; $started = Get-Date
  $end = $started.AddSeconds($TimeoutS)
  while ((Get-Date) -lt $end) {
    Start-Sleep -Milliseconds 500
    $w = Get-Wizard $Title
    if (-not $w) {
      # the uninstaller continues in a copy of itself, so a missing window counts as the end only after it stays away
      if ($pages.Count) { Start-Sleep 3; if (-not (Get-Wizard $Title)) { return [pscustomobject]@{ Done = $true; Pages = $pages; Boxes = $boxes } } }
      if (-not $pages.Count -and ((Get-Date) - $started).TotalSeconds -gt 60) { Write-Host "  ${Name}: no window appeared"; break }
      continue
    }
    $controls = [Qa.Win]::Controls($w.H)
    $page = Read-Page $controls
    if (-not $page.Button -or -not $page.Button.Visible -or -not $page.Button.Enabled) {
      if (-not $pages.Count -and ((Get-Date) - $started).TotalSeconds -gt 60) { Write-Host "  ${Name}: no button to click"; break }
      continue
    }
    # one click per page; the same page is clicked again only if nothing happened for 10 s
    if ($page.Label -eq $clicked -and ((Get-Date) - $clickedAt).TotalSeconds -lt 10) { continue }
    if ($page.Label -ne $clicked) {
      $pages += $page.Label; Write-Host "  ${Name}: $($page.Label)"; Save-Screen "$Name-$($pages.Count)"
      foreach ($c in ($controls | Where-Object { $_.Class -eq "Button" -and $_.Visible -and $_.Kind -in 2, 3 })) {      # check boxes
        $on = [Qa.Win]::Checked($c.H); $boxes[$c.Text] = $on
        Write-Host "  ${Name}:   check box '$($c.Text)' ticked=$on"
        # do not start the app from the last page: it is started from the Start menu below
        if ($c.Text -like "*Run*" -and $on) { [Qa.Win]::Click($c.H); Start-Sleep 1; Write-Host "  ${Name}:   unticked: $(-not [Qa.Win]::Checked($c.H))" }
      }
    }
    # BM_CLICK can be ignored while the dialog is not the active window: the second try sends the button's command itself
    if ($page.Label -eq $clicked) { Write-Host "  ${Name}:   no reaction, sending the button's command"; [Qa.Win]::Command($w.H, $page.Button.H) }
    else { [Qa.Win]::Click($page.Button.H) }
    $clicked = $page.Label; $clickedAt = Get-Date
  }
  Show-Dialogs
  Save-Screen "$Name-stuck"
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
  elseif (-not $DisposableMachine) { Record "installer brings WebView2" "NOT RUN" "WebView2 $before is already installed (-DisposableMachine not given)" }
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
  $exp = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer"; $polKey = "HKLM:\SOFTWARE\Policies\Microsoft\Windows\System"
  $ss = (Get-ItemProperty $exp -ErrorAction SilentlyContinue).SmartScreenEnabled
  $pol = (Get-ItemProperty $polKey -ErrorAction SilentlyContinue).EnableSmartScreen
  $turnedOn = $false
  if ($DisposableMachine -and $ss -notin "Warn", "RequireAdmin" -and $pol -ne 1) {
    # Windows 10/11 has SmartScreen on by default; CI images switch it off. Turned on here to see what a user sees.
    New-Item -Path $polKey -Force | Out-Null
    Set-ItemProperty $polKey -Name EnableSmartScreen -Value 1 -Type DWord
    Set-ItemProperty $polKey -Name ShellSmartScreenLevel -Value "Warn" -Type String
    Set-ItemProperty $exp -Name SmartScreenEnabled -Value "Warn" -Type String
    $turnedOn = $true
  }
  $state = "SmartScreen setting '$ss', policy '$pol', turned on for this test: $turnedOn"
  $known = @(Get-TopWindows | ForEach-Object { try { $_.Current.NativeWindowHandle } catch { } })
  Start-Process explorer.exe -ArgumentList "`"$dl`""            # the same path as a double click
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
  Write-Host "smartscreen.exe running: $([bool](Get-Process smartscreen -ErrorAction SilentlyContinue)); $state"
  Get-Process -Name "downloaded-setup" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
  Get-Process -Name "smartscreen" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
  # with smartscreen.exe gone, Explorer asks in its own older dialog; closed so that it does not stay over the next steps
  Start-Sleep 2
  [Qa.Win]::Dialogs() | Where-Object { $_.Text -like "Open File*Security Warning*" } | ForEach-Object { Write-Host "closing '$($_.Text)'"; [Qa.Win]::Close($_.H) }
  if ($warning) { Record "Windows warns about the downloaded unsigned installer" "PASS" "$state; $($warning.Substring(0, [Math]::Min(300, $warning.Length)))" }
  else { Record "Windows warns about the downloaded unsigned installer" "NOT RUN" "no warning on this machine ($state); new windows: $(($fresh | Select-Object -Unique -First 4) -join ' ## ')" }

  if ($turnedOn) {
    Remove-ItemProperty $polKey -Name EnableSmartScreen, ShellSmartScreenLevel -ErrorAction SilentlyContinue
    if ($ss) { Set-ItemProperty $exp -Name SmartScreenEnabled -Value $ss } else { Remove-ItemProperty $exp -Name SmartScreenEnabled -ErrorAction SilentlyContinue }
  }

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
    Write-Host "  notification state $($t.userState), ShellExperienceHost running $($t.shellHost), global switch '$($t.globalSwitch)'"
    if ($t.onScreen) { Record "the notification appeared on the screen" "PASS" "$($t.screenText)" }
    elseif ($t.control -eq "not shown") {
      # the same machine does not draw a notification of Windows PowerShell either, so nothing can be said about the app
      Record "the notification appeared on the screen" "NOT RUN" "this machine draws no notification banners at all (notification state $($t.userState); 6 = quiet time, the first hour of a new Windows account; a control notification from Windows PowerShell was accepted and not drawn either)"
    } else { Record "the notification appeared on the screen" "FAIL" "control notification: $($t.control) $($t.controlText)" }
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

  Assert "the button created the Task Scheduler entry" ([bool](Get-BackgroundTask)) $BackgroundTask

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
  Assert "deleting app data is offered and off by default" ($del.Count -eq 1 -and -not $wz.Boxes[$del[0]]) (($wz.Boxes.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ", ")
  Assert "the user's database is still there" (Test-Path $DbFile)
  Assert "the Task Scheduler entry is gone with the program" (-not (Get-BackgroundTask))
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
  if (@($Results | Where-Object { $_.status -eq "FAIL" }).Count -gt 0) {       # the reason must be in the job log, not only in the evidence
    Show-Diagnostics "after the failed step" 0
    Get-ChildItem (Join-Path $DataDir "logs") -Filter "backend.jsonl" -ErrorAction SilentlyContinue | ForEach-Object {
      Write-Host "backend.jsonl (warnings and errors, last 20):"
      Get-Content $_.FullName | Select-String '"(WARNING|ERROR|CRITICAL)"' | Select-Object -Last 20 | ForEach-Object { Write-Host "  $($_.Line)" }
    }
  }
  $Results | ConvertTo-Json -Depth 4 | Set-Content (Join-Path $OutDir "windows-user-test.json") -Encoding utf8
}
$count = { param($s) @($Results | Where-Object { $_.status -eq $s }).Count }
$pass = & $count "PASS"; $fail = & $count "FAIL"; $not = & $count "NOT RUN"
Write-Host "USER TEST RESULT: $pass passed, $fail failed, $not not run"
exit ([int]($fail -gt 0))
