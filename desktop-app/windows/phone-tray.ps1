# Phone tray: a DIY Phone Link. The Pi talks to the iPhone (phone-link/README.md); this keeps an SSH tunnel to it
# and shows battery in the tray icon, now playing + media controls in the menu, and a Windows toast per new phone
# notification (click: open the app; Messages toasts have an inline Reply box; dismissed on the phone: removed here).
# Left-click: messages/calls window (tether-web in a Brave/Edge app window). Windows PowerShell 5.1, no installs.
# Starts at login via the "Phone tray" shortcut in the Startup folder. -SelfTest prints status and exits.
# -ToastTest shows one sticky toast with a Reply box and prints what clicking it delivers (sends nothing).
param([switch]$SelfTest, [switch]$ToastTest)

# Your Pi's SSH login. Set the HOME_PI environment variable, or edit the default here.
$Pi = if ($env:HOME_PI) { $env:HOME_PI } else { 'pi@raspberrypi.local' }
$WebUrl = 'http://127.0.0.1:5135/'
$InfoUrl = 'http://127.0.0.1:5136'
$Title = 'Home Automation'  # the web page's <title> (phonelink tether-web patch), used to find its window

# One copy only (the Startup shortcut and a manual launch would fight over the tunnel ports).
$mutex = New-Object System.Threading.Mutex($false, 'Local\PhoneTray')
if (-not ($SelfTest -or $ToastTest) -and -not $mutex.WaitOne(0)) { exit }  # tests may run beside the tray

Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -Namespace W -Name U -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool ShowWindow(System.IntPtr h, int cmd);
[DllImport("user32.dll")] public static extern bool IsWindowVisible(System.IntPtr h);
[DllImport("user32.dll")] public static extern bool IsIconic(System.IntPtr h);
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(System.IntPtr h);
[DllImport("user32.dll")] public static extern bool PostMessage(System.IntPtr h, int msg, int w, int l);
[DllImport("user32.dll")] public static extern bool MoveWindow(System.IntPtr h, int x, int y, int w, int ht, bool repaint);
[DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern System.IntPtr FindWindow(string cls, string title);
[DllImport("user32.dll")] public static extern bool DestroyIcon(System.IntPtr h);
'@

# --- SSH tunnel (both ports), restarted whenever it drops: sleep, Wi-Fi changes, Pi reboots.
$script:ssh = $null
function Start-Tunnel {
    if ($script:ssh -and -not $script:ssh.HasExited) { return }
    $psi = New-Object System.Diagnostics.ProcessStartInfo 'ssh.exe'
    $psi.Arguments = "-N -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=2 -o ConnectTimeout=8 -L 5135:127.0.0.1:5135 -L 5136:127.0.0.1:5136 -L 8765:127.0.0.1:8765 $Pi"  # 8765: home-automation (TV / Home tabs)
    $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true; $psi.RedirectStandardInput = $true
    try { $script:ssh = [System.Diagnostics.Process]::Start($psi) } catch { $script:ssh = $null }
}

# --- Window: tether-web in a Brave app window (Edge if Brave is missing), centered; click the tray icon again to hide.
# Both are Chromium: same app window class, so Get-PhoneWindow finds either.
$edge = @("$env:ProgramFiles\BraveSoftware\Brave-Browser\Application\brave.exe",
          "$env:LOCALAPPDATA\BraveSoftware\Brave-Browser\Application\brave.exe",
          "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
          "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
function Get-PhoneWindow { [W.U]::FindWindow('Chrome_WidgetWin_1', $Title) }
function Show-Phone([switch]$Toggle) {
    $h = Get-PhoneWindow
    if ($h -ne [IntPtr]::Zero) {
        if ($Toggle -and [W.U]::IsWindowVisible($h) -and -not [W.U]::IsIconic($h)) { [void][W.U]::ShowWindow($h, 0); return }
        [void][W.U]::ShowWindow($h, 9); [void][W.U]::SetForegroundWindow($h); return
    }
    $area = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
    $w = [Math]::Min(1200, $area.Width - 40); $ht = [Math]::Min(820, $area.Height - 40)
    # First launch only: hand the home-automation API token to the app (TV / Home tabs) in the URL fragment, which
    # never reaches a server. Read from the Pi over SSH, so it is never written to disk on the PC; the marker file
    # keeps it off later command lines.
    $url = $WebUrl
    $marker = Join-Path $env:LOCALAPPDATA "PhoneTray\ha-token-handed-over-$([IO.Path]::GetFileNameWithoutExtension($edge))"  # per browser: separate storage
    if (-not (Test-Path $marker)) {
        $tok = (& ssh.exe -o BatchMode=yes -o ConnectTimeout=8 $Pi "sed -n 's/^API_TOKEN=//p' ~/home-automation/secrets.env" 2>$null | Select-Object -First 1)
        if ($tok) {
            $url = "$WebUrl#ha-token=$([uri]::EscapeDataString($tok.Trim()))"
            New-Item -ItemType Directory -Force (Split-Path $marker) | Out-Null
            Set-Content -Path $marker -Value (Get-Date -Format s)
        }
    }
    # Installed as an Edge app (own taskbar icon and name)? Launch that, unless the token still has to be handed over.
    $installed = Get-ChildItem "$env:APPDATA\Microsoft\Windows\Start Menu\Programs" -Recurse -Include "Home Automation.lnk" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($installed -and $url -eq $WebUrl) { Start-Process $installed.FullName }
    else { Start-Process $edge -ArgumentList @("--app=$url") }
    for ($i = 0; $i -lt 50; $i++) {  # Edge ignores size flags when it is already running, so place it ourselves
        $h = Get-PhoneWindow
        if ($h -ne [IntPtr]::Zero) { [void][W.U]::MoveWindow($h, $area.Left + ($area.Width - $w) / 2, $area.Top + ($area.Height - $ht) / 2, $w, $ht, $true); return }
        Start-Sleep -Milliseconds 100
    }
}

# --- Icon: a battery (vertical, with a nub on top) filled to the iPhone's charge, green / amber / red; empty grey
# outline with "?" when the level is unknown (phone or Pi out of reach).
$script:lastIconKey = ''
function Set-Icon($pct) {
    $key = "$pct"; if ($key -eq $script:lastIconKey) { return }; $script:lastIconKey = $key
    $bmp = New-Object System.Drawing.Bitmap 32, 32
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = 'AntiAlias'; $g.TextRenderingHint = 'AntiAliasGridFit'
    $fill = if ($null -eq $pct) { [System.Drawing.Color]::FromArgb(110, 110, 125) }
            elseif ($pct -le 20) { [System.Drawing.Color]::FromArgb(235, 87, 87) }
            elseif ($pct -le 40) { [System.Drawing.Color]::FromArgb(240, 180, 60) }
            else { [System.Drawing.Color]::FromArgb(80, 200, 120) }
    $outline = New-Object System.Drawing.Pen ([System.Drawing.Color]::FromArgb(235, 235, 242)), 2.4
    $g.FillRectangle((New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(235, 235, 242))), 11, 1, 10, 4)   # nub
    $g.DrawRectangle($outline, 6, 5, 20, 25)                                                                                       # body
    if ($null -ne $pct) {
        $inner = 21  # height of the fill area inside the outline
        $h = [Math]::Max(1, [Math]::Round($inner * [Math]::Min(100, [Math]::Max(0, $pct)) / 100))
        $g.FillRectangle((New-Object System.Drawing.SolidBrush $fill), 8, (7 + $inner - $h), 16, $h)
    } else {
        $font = New-Object System.Drawing.Font 'Segoe UI', 17, ([System.Drawing.FontStyle]::Bold), ([System.Drawing.GraphicsUnit]::Pixel)
        $fmt = New-Object System.Drawing.StringFormat; $fmt.Alignment = 'Center'; $fmt.LineAlignment = 'Center'
        $g.DrawString('?', $font, (New-Object System.Drawing.SolidBrush $fill), (New-Object System.Drawing.RectangleF 6, 6, 20, 24), $fmt)
    }
    $g.Dispose()
    $old = $tray.Icon
    $tray.Icon = [System.Drawing.Icon]::FromHandle($bmp.GetHicon())
    if ($old) { [void][W.U]::DestroyIcon($old.Handle) }
}

function Clip([string]$s, [int]$n) { if ($s.Length -le $n) { $s } else { $s.Substring(0, $n - 1) + [char]0x2026 } }

# --- Toasts (WinRT). PowerShell cannot subscribe to WinRT events, so a tiny C# sink queues each toast's Activated
# event (key = toast tag) and the 1 s timer handles it on the UI thread. If any of this fails: plain balloon tips.
$Aumid = 'HomeAutomationKit.PhoneTray'
$script:notifier = $null
try {
    $k = "HKCU:\Software\Classes\AppUserModelId\$Aumid"  # registers the toast sender name ("iPhone") for an unpackaged app
    if (-not (Test-Path $k)) { New-Item $k -Force | Out-Null }
    Set-ItemProperty $k DisplayName 'iPhone'; Set-ItemProperty $k IconUri (Join-Path $PSScriptRoot 'phone.ico')
    [void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
    [void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
    Add-Type -TypeDefinition @'
using System; using System.Collections.Concurrent; using System.Runtime.InteropServices.WindowsRuntime;
public class ToastSink {
    public static ConcurrentQueue<object[]> Q = new ConcurrentQueue<object[]>();
    string key; ToastSink(string k) { key = k; }
    public void On<A, B>(A s, B e) { Q.Enqueue(new object[] { key, e }); }
    public static void Hook(object toast, string key) {
        var ev = toast.GetType().GetEvent("Activated"); var t = ev.EventHandlerType;
        var p = t.GetMethod("Invoke").GetParameters();
        var h = Delegate.CreateDelegate(t, new ToastSink(key), typeof(ToastSink).GetMethod("On").MakeGenericMethod(p[0].ParameterType, p[1].ParameterType));
        var add = Delegate.CreateDelegate(typeof(Func<,>).MakeGenericType(t, typeof(EventRegistrationToken)), toast, ev.GetAddMethod());
        var rem = Delegate.CreateDelegate(typeof(Action<EventRegistrationToken>), toast, ev.GetRemoveMethod());
        typeof(WindowsRuntimeMarshal).GetMethod("AddEventHandler").MakeGenericMethod(t).Invoke(null, new object[] { add, rem, h });
    }
}
'@
    $script:notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($Aumid)
} catch { $script:notifier = $null }
$script:toasts = [ordered]@{}  # tag -> @{ toast; reply }: keeps the toast (and its event hook) alive, last 200 only

function Tag-Of([string]$s) { if ($s.Length -le 64) { $s } else { "h$($s.GetHashCode())" } }  # Windows caps tags at 64

# Show (or replace: same tag) a toast. $reply = @{ thread; name } adds an inline Reply box.
function Show-Toast([string]$tag, [string]$head, [string]$body, $reply) {
    if (-not $script:notifier) { $tray.ShowBalloonTip(6000, (Clip $head 63), (Clip $body 250), 'None'); return }
    $esc = { param($s) [System.Security.SecurityElement]::Escape($s) }
    $actions = ''
    if ($reply) {
        $actions = "<actions><input id=`"reply`" type=`"text`" placeHolderContent=`"$(& $esc "Reply to $($reply.name)")`"/>" +
                   '<action content="Send" arguments="reply" hint-inputId="reply"/></actions>'
    }
    $sticky = if ($ToastTest) { ' scenario="reminder"' } else { '' }
    $x = New-Object Windows.Data.Xml.Dom.XmlDocument
    $x.LoadXml("<toast launch=`"open`"$sticky><visual><binding template=`"ToastGeneric`"><text>$(& $esc (Clip $head 63))</text>" +
               "<text>$(& $esc (Clip $body 250))</text></binding></visual>$actions</toast>")
    $t = New-Object Windows.UI.Notifications.ToastNotification $x
    $tag = Tag-Of $tag; $t.Tag = $tag; $t.Group = 'phone'
    try { [ToastSink]::Hook($t, $tag) } catch { }
    try { $script:notifier.Show($t) } catch { return }
    $script:toasts.Remove($tag); $script:toasts[$tag] = @{ toast = $t; reply = $reply }
    while ($script:toasts.Count -gt 200) { $script:toasts.RemoveAt(0) }
}

function Remove-Toast([string]$tag) {
    $tag = Tag-Of $tag
    if (-not $script:notifier -or -not $script:toasts.Contains($tag)) { return }
    try { [Windows.UI.Notifications.ToastNotificationManager]::History.Remove($tag, 'phone', $Aumid) } catch { }
    $script:toasts.Remove($tag)
}

# --- Inline reply on Messages toasts (same rules as phone-tray-linux.py).
function Tel-Key([string]$raw) {  # tetherd's 1:1 thread key for a number
    $d = $raw -replace '\D', ''
    if ($d.Length -eq 10) { "tel:+1$d" } elseif ($d.Length -eq 11 -and $d.StartsWith('1')) { "tel:+$d" }
    elseif ($d.Length -ge 7) { "tel:+$d" } else { '' }
}
$script:contacts = $null; $script:contactsAt = [DateTime]::MinValue
function Get-ReplyTarget($e) {  # @{ thread; name } or $null. Named group: subtitle = group name. 1:1: sender's first number.
    $title = "$($e.title)"; $sub = "$($e.subtitle)"
    if ($sub -and -not $sub.ToLower().StartsWith('to you')) { return @{ thread = 'group:name:' + (($sub.ToLower() -split '\s+' | Where-Object { $_ }) -join '-'); name = $sub } }
    if ($sub) { return $null }  # unnamed group: only the Messages tab can reply
    if (((Get-Date) - $script:contactsAt).TotalMinutes -gt 10) {
        try { $script:contacts = Invoke-RestMethod "$InfoUrl/contacts" -TimeoutSec 5; $script:contactsAt = Get-Date } catch { }
    }
    $c = if ($script:contacts -and $title) { $script:contacts.PSObject.Properties[$title.ToLower()] } else { $null }
    $tels = @(if ($c) { $c.Value.tels })
    $thread = if ($tels.Count) { Tel-Key $tels[0] } else { '' }
    if ($thread) { @{ thread = $thread; name = $title } } else { $null }
}
$script:pending = @{}  # operation id -> @{ target; text; at }: sends waiting for tetherd's bt_send_result
function Send-Reply($target, [string]$text) {
    $op = [guid]::NewGuid().ToString('N')
    $json = @{ command = 'bt_send_message'; thread = $target.thread; body = $text; operation_id = $op } | ConvertTo-Json -Compress
    try {
        [void](Invoke-RestMethod "$($WebUrl)api/v1/commands" -Method Post -TimeoutSec 10 -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($json)))
    } catch { Show-Toast "fail-$op" "Not sent to $($target.name)" ("Could not reach the Pi. " + (Clip $text 200)) $target; return }
    $script:pending[$op] = @{ target = $target; text = $text; at = Get-Date }
    Show-Toast $op "Sending to $($target.name)$([char]0x2026)" (Clip $text 250)
}
function Read-SendResult($e) {
    $op = "$($e.operation_id)"; $p = $script:pending[$op]
    if (-not $p) { return }
    $script:pending.Remove($op)
    if ($e.success) { Show-Toast $op "Sent to $($p.target.name)" (Clip $p.text 250) }
    else {
        $why = if ($e.message) { $e.message } else { 'The iPhone did not send it.' }
        Show-Toast $op "Not sent to $($p.target.name)" ("$why`n" + (Clip $p.text 200)) $p.target
    }
}
function Expire-Pending {
    foreach ($op in @($script:pending.Keys)) {
        $p = $script:pending[$op]
        if (((Get-Date) - $p.at).TotalSeconds -gt 60) {
            $script:pending.Remove($op)
            Show-Toast $op "Maybe not sent to $($p.target.name)" 'No answer from the iPhone; check it before retrying.' $p.target
        }
    }
}
function Read-ToastClicks {
    if (-not $script:notifier) { return }
    $r = $null
    while ([ToastSink]::Q.TryDequeue([ref]$r)) {
        $a = [Windows.UI.Notifications.ToastActivatedEventArgs]$r[1]
        $entry = $script:toasts[$r[0]]
        if ($a.Arguments -ne 'reply') { if ($ToastTest) { "clicked: $($r[0])" } else { Show-Phone }; continue }
        $text = "$($a.UserInput['reply'])".Trim()
        if ($ToastTest) { "reply: '$text' to $($entry.reply.thread)"; continue }
        if ($entry -and $entry.reply -and $text) { Send-Reply $entry.reply $text }
    }
}
# Known harmless iPhone alerts: no toast (still in the app window). Shortcuts' Send Steps fails like this when Messages
# opens while the phone is locked (CarPlay, Siri); the next run uploads the steps anyway.
$Quiet = @(, @('com.apple.shortcuts', 'Protected health data is inaccessible'))

# --- Live phone notifications: a background runspace reads tether-web's event stream (SSE) into a queue.
$queue = [System.Collections.Concurrent.ConcurrentQueue[string]]::new()
$reader = [PowerShell]::Create()
[void]$reader.AddScript({
    param($q, $url)
    while ($true) {
        try {
            $req = [System.Net.HttpWebRequest]::Create($url)
            $req.Accept = 'text/event-stream'; $req.Timeout = 10000; $req.ReadWriteTimeout = 120000
            $resp = $req.GetResponse()
            $q.Enqueue('{"command":"_stream_open"}')
            $sr = New-Object System.IO.StreamReader($resp.GetResponseStream())
            while ($null -ne ($line = $sr.ReadLine())) { if ($line.StartsWith('data:')) { $q.Enqueue($line.Substring(5).Trim()) } }
        } catch { }
        Start-Sleep -Seconds 5
    }
}).AddArgument($queue).AddArgument("$($WebUrl)api/v1/events")
$script:streamOpened = [DateTime]::MaxValue
$script:seen = @{}

function Read-Events {
    $raw = $null
    while ($queue.TryDequeue([ref]$raw)) {
        try { $e = $raw | ConvertFrom-Json } catch { continue }
        if ($e.command -eq '_stream_open') { $script:streamOpened = Get-Date; continue }
        if ($e.command -eq 'bt_send_result') { Read-SendResult $e; continue }
        if ($e.command -eq 'bt_notification_removed') { Remove-Toast "$($e.uid)"; continue }  # dismissed on the iPhone
        # Not filtering on "silent": iOS sets it whenever the phone is on silent or in use, i.e. most of the time.
        if ($e.command -ne 'bt_notification') { continue }
        # On (re)connect the iPhone replays what is already in Notification Center: alert only on new ones.
        if (((Get-Date) - $script:streamOpened).TotalSeconds -lt 10) { $script:seen["$($e.uid)"] = 1; continue }
        if ($script:seen.ContainsKey("$($e.uid)")) { continue }
        $script:seen["$($e.uid)"] = 1
        # Focus / Do Not Disturb / Sleep on the iPhone (set by an iOS Shortcut, see phonelink/README.md): stay quiet.
        # The notification still shows in the app window.
        if ($script:status -and $script:status.focus -and $script:status.focus.on) { continue }
        $text = "$($e.title) $($e.subtitle) $($e.body)"
        if ($Quiet | Where-Object { "$($e.app_id)".ToLower() -eq $_[0] -and $text.Contains($_[1]) }) { continue }
        $head = (@($e.app_name, $e.title) | Where-Object { $_ }) -join ': '
        $body = (@($e.subtitle, $e.body) | Where-Object { $_ }) -join "`n"
        if (-not $body) { $body = ' ' }
        $reply = if ($e.app_id -eq 'com.apple.MobileSMS') { Get-ReplyTarget $e } else { $null }
        Show-Toast "$($e.uid)" $head $body $reply
    }
    Read-ToastClicks
}

# --- Status from the Pi helper: battery + now playing.
$script:status = $null
function Update-Status {
    Start-Tunnel
    try { $s = Invoke-RestMethod "$InfoUrl/status" -TimeoutSec 2 } catch { $s = $null }
    $script:status = $s
    if (-not $s -or -not $s.connected) {
        Set-Icon $null
        $tray.Text = if ($s) { 'Phone: iPhone not connected to the Pi' } else { 'Phone: Pi not reachable' }
        $nowItem.Text = 'Not connected'; foreach ($m in $mediaItems) { $m.Enabled = $false }
        return
    }
    # Exact % comes over the iPhone's LE link, which drops at times: then use the last exact reading (with its time)
    # instead of nothing. ([int]$null would be 0 and draw a red "0".)
    if ($null -ne $s.battery) { $pct = [int]$s.battery; $batt = "$pct%" }
    elseif ($s.battery_last) {
        $pct = [int]$s.battery_last.value
        $batt = "$pct% at " + ([DateTimeOffset]::FromUnixTimeSeconds([int64]$s.battery_last.at).LocalDateTime.ToString('h:mm tt'))
    } else { $pct = $null; $batt = 'battery unknown' }
    Set-Icon $pct
    $t = $s.track; $p = $s.player
    if ($t.title) {
        $icon = if ($p.state -eq 'playing') { [char]0x25B6 } else { [char]0x23F8 }
        $nowItem.Text = Clip "$icon $($t.title) - $($t.artist)  ($($p.name))" 70
        $tray.Text = Clip "iPhone $batt | $icon $($t.title)" 63
        $playItem.Text = if ($p.state -eq 'playing') { 'Pause' } else { 'Play' }
        foreach ($m in $mediaItems) { $m.Enabled = $true }
    } else {
        $nowItem.Text = 'Nothing playing'; $tray.Text = Clip "iPhone $batt" 63
        foreach ($m in $mediaItems) { $m.Enabled = $false }
    }
}

function Send-Media($cmd) {
    try { [void](Invoke-RestMethod "$InfoUrl/media/$cmd" -Method Post -Headers @{ 'X-Phonelink' = '1' } -TimeoutSec 5) } catch { }
    Start-Sleep -Milliseconds 400; Update-Status
}

# --- Tray + menu.
$tray = New-Object System.Windows.Forms.NotifyIcon
$menu = New-Object System.Windows.Forms.ContextMenuStrip
[void]$menu.Items.Add('Open messages and calls', $null, { Show-Phone })
[void]$menu.Items.Add('-')
$nowItem = $menu.Items.Add('Not connected'); $nowItem.Enabled = $false
$prevItem = $menu.Items.Add('Previous', $null, { Send-Media 'previous' })
$playItem = $menu.Items.Add('Play', $null, { Send-Media 'toggle' })
$nextItem = $menu.Items.Add('Next', $null, { Send-Media 'next' })
$backItem = $menu.Items.Add('Back 15 seconds', $null, { Send-Media 'skipback' })
$fwdItem = $menu.Items.Add('Forward 15 seconds', $null, { Send-Media 'skipfwd' })
$volUpItem = $menu.Items.Add('Volume up', $null, { Send-Media 'volup' })
$volDownItem = $menu.Items.Add('Volume down', $null, { Send-Media 'voldown' })
$mediaItems = @($prevItem, $playItem, $nextItem, $backItem, $fwdItem, $volUpItem, $volDownItem)
[void]$menu.Items.Add('-')
[void]$menu.Items.Add('Quit', $null, {
    $h = Get-PhoneWindow
    if ($h -ne [IntPtr]::Zero) { [void][W.U]::PostMessage($h, 0x10, 0, 0) }  # WM_CLOSE
    if ($script:ssh -and -not $script:ssh.HasExited) { $script:ssh.Kill() }
    $tray.Visible = $false
    [System.Windows.Forms.Application]::Exit()
})
$tray.ContextMenuStrip = $menu
$tray.add_MouseClick({ param($s, $e) if ($e.Button -eq 'Left') { Show-Phone -Toggle } })
$tray.add_BalloonTipClicked({ Show-Phone })
$menu.add_Opening({ Update-Status })
Set-Icon $null; $tray.Text = 'Phone: connecting'
$tray.Visible = $true

Start-Tunnel
[void]$reader.BeginInvoke()

if ($ToastTest) {
    "toasts: $([bool]$script:notifier)"
    Show-Toast 'toast-test' 'Messages: Toast test' 'Click Send (the reply is printed, not sent), or click the toast body.' @{ thread = 'tel:+10000000000'; name = 'Toast test' }
    for ($i = 0; $i -lt 6000; $i++) { $out = Read-ToastClicks; if ($out) { $out; break }; Start-Sleep -Milliseconds 100 }
    if (-not $out) { 'no click in 10 minutes' }
    Remove-Toast 'toast-test'; if (-not $script:ssh.HasExited) { $script:ssh.Kill() }; $tray.Visible = $false; return
}

if ($SelfTest) {
    for ($i = 0; $i -lt 20 -and -not ($script:status -and $script:status.connected); $i++) { Start-Sleep 1; Update-Status }
    Start-Sleep 3; Read-Events
    "tunnel: $(-not $script:ssh.HasExited)  stream opened: $($script:streamOpened -ne [DateTime]::MaxValue)"
    "toasts: $([bool]$script:notifier)  tooltip: $($tray.Text)"; "menu: $($nowItem.Text) | play item: $($playItem.Text) enabled $($playItem.Enabled)"
    if (-not $script:ssh.HasExited) { $script:ssh.Kill() }; $tray.Visible = $false; $reader.Stop(); return
}

$statusTimer = New-Object System.Windows.Forms.Timer; $statusTimer.Interval = 5000
$statusTimer.add_Tick({ Update-Status; Expire-Pending }); $statusTimer.Start()
$eventTimer = New-Object System.Windows.Forms.Timer; $eventTimer.Interval = 1000
$eventTimer.add_Tick({ Read-Events }); $eventTimer.Start()
Update-Status
[System.Windows.Forms.Application]::Run()
if ($script:ssh -and -not $script:ssh.HasExited) { $script:ssh.Kill() }
