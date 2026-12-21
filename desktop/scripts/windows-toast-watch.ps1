<#
.SYNOPSIS
  Watches the screen for a Windows notification (toast) and reads the notification history of an app.
.DESCRIPTION
  Must run in Windows PowerShell 5.1 (powershell.exe): it uses the WinRT notification API and UI Automation.
  Every 300 ms it looks for a toast window that contains -Text; at the end it reads the app's Action Center history.
  Stops when -StopFile appears or after -Seconds. Writes a JSON result to -Out.
#>
param([string]$AppId, [string]$Text, [string]$Out, [string]$StopFile, [int]$Seconds = 600)
$ErrorActionPreference = "Continue"
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$A = [System.Windows.Automation.AutomationElement]
$r = [ordered]@{ onScreen = $false; screenText = ""; screenClass = ""; otherWindows = @(); history = @(); setting = ""; error = "" }
$seen = @{}
$end = (Get-Date).AddSeconds($Seconds)
while ((Get-Date) -lt $end -and -not (Test-Path $StopFile)) {
  try {
    $tops = $A::RootElement.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($w in $tops) {
      $key = "$($w.Current.ClassName) | $($w.Current.Name)"
      if (-not $seen.ContainsKey($key)) { $seen[$key] = $true }
      if ($r.onScreen) { continue }
      if ($w.Current.ClassName -notmatch "CoreWindow|Toast|Xaml" -and $w.Current.Name -notmatch "notification") { continue }
      $names = @($w.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition) |
        ForEach-Object { $_.Current.Name } | Where-Object { $_ })
      if (($names -join " | ") -like "*$Text*" -and -not $w.Current.IsOffscreen) {
        $r.onScreen = $true; $r.screenClass = $key; $r.screenText = ($names | Select-Object -Unique -First 8) -join " | "
      }
    }
  } catch { $r.error = $_.Exception.Message }
  Start-Sleep -Milliseconds 300
}
$r.otherWindows = @($seen.Keys)
try {
  [void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
  $r.setting = [string][Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($AppId).Setting
  $r.history = @([Windows.UI.Notifications.ToastNotificationManager]::History.GetHistory($AppId) |
    ForEach-Object { ($_.Content.GetElementsByTagName("text") | ForEach-Object { $_.InnerText }) -join " | " })
} catch { $r.error = "$($r.error) history: $($_.Exception.Message)" }
$r | ConvertTo-Json -Depth 4 | Set-Content $Out -Encoding utf8
