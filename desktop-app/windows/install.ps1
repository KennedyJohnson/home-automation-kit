# Sets up the phone tray on Windows: a Startup shortcut so it runs at login, and a scheduled task that restarts it
# every 5 minutes if it isn't running. Run once from this folder:
#   powershell -ExecutionPolicy Bypass -File install.ps1 -Pi you@your-pi.local
param([Parameter(Mandatory = $true)][string]$Pi)

$script = Join-Path $PSScriptRoot 'phone-tray.ps1'
# conhost --headless keeps a console window from flashing up at login.
$target = "$env:WINDIR\System32\conhost.exe"
$argLine = "--headless powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`""

[Environment]::SetEnvironmentVariable('HOME_PI', $Pi, 'User')

$lnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'Phone tray.lnk'
$sh = New-Object -ComObject WScript.Shell
$s = $sh.CreateShortcut($lnk)
$s.TargetPath = $target
$s.Arguments = $argLine
$s.IconLocation = (Join-Path $PSScriptRoot 'phone.ico')
$s.Save()

$action = New-ScheduledTaskAction -Execute $target -Argument $argLine
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
Register-ScheduledTask -TaskName 'PhoneTrayWatchdog' -Action $action -Trigger $trigger -Force | Out-Null

Write-Host "Done. HOME_PI=$Pi, Startup shortcut: $lnk, watchdog task: PhoneTrayWatchdog"
Write-Host "Test it: powershell -File `"$script`" -SelfTest"
