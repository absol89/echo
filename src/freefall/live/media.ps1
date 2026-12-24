# Echo: Windows' media sessions (what the volume flyout shows), for live/media.py.
# Writes one JSON line with the sessions, reads one line "<verb> <index>" (or nothing), writes {"ok": ...}.
# Titles are never read: they come from web pages and say what the user watches.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Wait-Op($op, $type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($op))
    if (-not $task.Wait(3000)) { throw 'timed out' }
    $task.Result
}
$type = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]
$manager = Wait-Op ($type::RequestAsync()) $type
$sessions = @($manager.GetSessions())
$current = $manager.GetCurrentSession()
$currentId = if ($current) { $current.SourceAppUserModelId } else { '' }
$rows = @($sessions | ForEach-Object {
        @{ app = [string]$_.SourceAppUserModelId; status = [string]$_.GetPlaybackInfo().PlaybackStatus
            current = ($_.SourceAppUserModelId -eq $currentId) }
    })
[Console]::Out.WriteLine((ConvertTo-Json -Compress -Depth 4 -InputObject @{ sessions = $rows }))
[Console]::Out.Flush()
$line = [Console]::In.ReadLine()
if (-not $line) { exit 0 }
$verb, $index = $line.Trim() -split ' '
$s = $sessions[[int]$index]
$op = switch ($verb) {
    'play' { $s.TryPlayAsync() }
    'pause' { $s.TryPauseAsync() }
    'next' { $s.TrySkipNextAsync() }
    'previous' { $s.TrySkipPreviousAsync() }
}
$ok = [bool](Wait-Op $op ([bool]))
[Console]::Out.WriteLine((ConvertTo-Json -Compress -InputObject @{ ok = $ok }))
