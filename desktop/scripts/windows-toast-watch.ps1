<#
.SYNOPSIS
  Watches the screen for a Windows notification (toast) and reads the notification history of an app.
.DESCRIPTION
  Must run in Windows PowerShell 5.1 (powershell.exe): it uses the WinRT notification API and UI Automation.
  Every 300 ms it looks for a toast window that contains -Text; at the end it reads the app's Action Center history.
  If the toast was never seen, it sends a control notification from Windows PowerShell itself: when that one is not
  drawn either, the machine shows no banners and the missing banner says nothing about the app.
  Stops when -StopFile appears or after -Seconds. Writes a JSON result to -Out.
#>
param([string]$AppId, [string]$Text, [string]$Out, [string]$StopFile, [int]$Seconds = 600)
$ErrorActionPreference = "Continue"
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type -Namespace Qa -Name Shell -MemberDefinition '[DllImport("shell32.dll")] public static extern int SHQueryUserNotificationState(out int s);'
$A = [System.Windows.Automation.AutomationElement]
$Children = [System.Windows.Automation.TreeScope]::Children
$Descendants = [System.Windows.Automation.TreeScope]::Descendants
$All = [System.Windows.Automation.Condition]::TrueCondition
$r = [ordered]@{ onScreen = $false; screenText = ""; screenClass = ""; otherWindows = @(); history = @(); setting = ""; error = ""
                 control = "not needed"; controlText = ""; userState = 0; shellHost = $false; globalSwitch = "" }
$seen = @{}

function Find-Toast([string]$Wanted) {
  foreach ($w in $A::RootElement.FindAll($Children, $All)) {
    try {
      $key = "$($w.Current.ClassName) | $($w.Current.Name)"
      $seen[$key] = $true
      if ($w.Current.ClassName -notmatch "CoreWindow|Toast|Xaml" -and $w.Current.Name -notmatch "notification") { continue }
      if ($w.Current.IsOffscreen) { continue }
      $names = @($w.FindAll($Descendants, $All) | ForEach-Object { $_.Current.Name } | Where-Object { $_ })
      if (($names -join " | ") -like "*$Wanted*") { return @{ Key = $key; Text = ($names | Select-Object -Unique -First 8) -join " | " } }
    } catch { }
  }
  return $null
}

$end = (Get-Date).AddSeconds($Seconds)
while ((Get-Date) -lt $end -and -not (Test-Path $StopFile)) {
  if (-not $r.onScreen) {
    $hit = Find-Toast $Text
    if ($hit) { $r.onScreen = $true; $r.screenClass = $hit.Key; $r.screenText = $hit.Text }
  }
  Start-Sleep -Milliseconds 300
}
try {
  $state = 0; [void][Qa.Shell]::SHQueryUserNotificationState([ref]$state); $r.userState = $state       # 5 = accepts notifications
  $r.shellHost = [bool](Get-Process ShellExperienceHost -ErrorAction SilentlyContinue)
  $r.globalSwitch = [string](Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\PushNotifications" -ErrorAction SilentlyContinue).ToastEnabled
  [void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
  [void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
  $r.setting = [string][Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($AppId).Setting
  $r.history = @([Windows.UI.Notifications.ToastNotificationManager]::History.GetHistory($AppId) |
    ForEach-Object { ($_.Content.GetElementsByTagName("text") | ForEach-Object { $_.InnerText }) -join " | " })
  if (-not $r.onScreen) {
    $ps = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
    $xml = New-Object Windows.Data.Xml.Dom.XmlDocument
    $xml.LoadXml('<toast><visual><binding template="ToastGeneric"><text>Control banner</text><text>QA</text></binding></visual></toast>')
    [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($ps).Show((New-Object Windows.UI.Notifications.ToastNotification $xml))
    $hit = $null
    $until = (Get-Date).AddSeconds(12)
    while (-not $hit -and (Get-Date) -lt $until) { $hit = Find-Toast "Control banner"; Start-Sleep -Milliseconds 200 }
    $accepted = @([Windows.UI.Notifications.ToastNotificationManager]::History.GetHistory($ps)).Count -gt 0
    if ($hit) { $r.control = "shown"; $r.controlText = $hit.Text }
    elseif ($accepted) { $r.control = "not shown" }
    else { $r.control = "not accepted by Windows" }
  }
} catch { $r.error = "$($r.error) $($_.Exception.Message)" }
$r.otherWindows = @($seen.Keys)
$r | ConvertTo-Json -Depth 4 | Set-Content $Out -Encoding utf8
