# Echo: the text of the document in the foreground window (a browser page, a PDF,
# a Word document) through UI Automation, the way a screen reader gets it.
# With -Serve it stays (pagetext.py, PageWorker): one line in, a number, reads the window then in front; one line out,
# "number window errors text", the text as base64. It ends when its input does. Both ways are the same Read-Front.
# "number job" (base64 of JSON) does what pageact.ps1 can do in that window instead, and answers in the same form.
param([int]$Max = 400000, [switch]$Serve)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
Add-Type @"
using System; using System.Runtime.InteropServices;
public static class EchoFG { [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern uint GetDpiForWindow(IntPtr window);
  [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr window, uint which);
  [DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr window);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr window, out uint process); }
"@
$A = [System.Windows.Automation.AutomationElement]
# The window this one belongs to, when that can be used beside it. A browser's find bar is a window of its own: with the
# keyboard in it the page was "no readable page" (2026-12-23). One that is switched off waits for a dialog: only the dialog counts.
function Get-Behind([IntPtr]$Window) {
  $owner = [EchoFG]::GetWindow($Window, 4); [uint32]$mine = 0; [uint32]$its = 0
  [void][EchoFG]::GetWindowThreadProcessId($Window, [ref]$mine); [void][EchoFG]::GetWindowThreadProcessId($owner, [ref]$its)
  if ($owner -ne [IntPtr]::Zero -and $its -eq $mine -and [EchoFG]::IsWindowEnabled($owner)) { $owner }
}
function Read-Front([IntPtr]$Front) {
$win = $A::FromHandle($Front)
$cond = New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty, [System.Windows.Automation.ControlType]::Document)
$doc = $win.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
if (-not $doc -and ($behind = Get-Behind $Front)) {
  $doc = $A::FromHandle($behind).FindFirst([System.Windows.Automation.TreeScope]::Descendants, $cond)
  if ($doc) { $win = $A::FromHandle($behind) }
}
"TITLE: " + $win.Current.Name
if (-not $doc) { "NO_DOCUMENT"; return }
$tp = $null
if ($doc.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$tp)) {
  $text = $tp.DocumentRange.GetText($Max)
  $text
  # The words beside a radio button or a tick box belong to the control, not to the page's text: a quiz page read as
  # its question alone (2026-12-22). What the fields hold is told too; a password field never.
  if ($text.Length -lt 40000) {
    $CT = [System.Windows.Automation.ControlType]
    $kinds = @($CT::RadioButton, $CT::CheckBox, $CT::Edit, $CT::ComboBox, $CT::Spinner, $CT::Slider | ForEach-Object { New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty, $_) })
    $or = New-Object System.Windows.Automation.OrCondition($kinds + (New-Object System.Windows.Automation.PropertyCondition($A::IsTogglePatternAvailableProperty, $true)))
    $RanP = [System.Windows.Automation.RangeValuePattern]
    $c = New-Object System.Windows.Automation.CacheRequest
    $ValP = [System.Windows.Automation.ValuePattern]; $TogP = [System.Windows.Automation.TogglePattern]; $SelP = [System.Windows.Automation.SelectionItemPattern]
    foreach ($x in $A::NameProperty, $A::ControlTypeProperty, $A::IsPasswordProperty, $A::IsOffscreenProperty, $ValP::ValueProperty, $TogP::ToggleStateProperty, $RanP::ValueProperty, $SelP::IsSelectedProperty) { $c.Add($x) }
    $scope = $c.Activate()
    $all = $doc.FindAll([System.Windows.Automation.TreeScope]::Descendants, $or)
    $scope.Dispose()
    if ($all.Count) { "FORM_FIELDS" }
    $n = $lists = 0; $entry = New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty, $CT::ListItem)
    foreach ($e in $all) {
      if ($n++ -ge 80) { "and more fields"; break }
      $name = ($e.Cached.Name -replace "\s+", " ").Trim(); $type = $e.Cached.ControlType
      if ($name.Length -gt 120) { $name = $name.Substring(0, 120) }
      if ($type -eq $CT::RadioButton) { "choice: $name" + $(if ($e.GetCachedPropertyValue($SelP::IsSelectedProperty) -eq $true) { " (chosen)" }) }
      elseif ($type -eq $CT::Spinner -or $type -eq $CT::Slider) { "field: $name = $($e.GetCachedPropertyValue($RanP::ValueProperty))" }
      elseif ($type -eq $CT::Button) { "switch: $name" + $(if ("$($e.GetCachedPropertyValue($TogP::ToggleStateProperty))" -eq "On") { " (on)" } else { " (off)" }) }
      elseif ($type -eq $CT::CheckBox) { "tick box: $name" + $(if ("$($e.GetCachedPropertyValue($TogP::ToggleStateProperty))" -eq "On") { " (ticked)" } else { " (not ticked)" }) }
      elseif ($e.Cached.IsPassword) { "field: $name (password)" }
      elseif ($type -eq $CT::ComboBox -and $lists++ -lt 12 -and ($items = $e.FindAll([System.Windows.Automation.TreeScope]::Descendants, $entry)).Count) {
        # "field: Label = Work" was typed into; it is a list with Work, Family and Finance (2026-12-23).
        $names = @($items | Select-Object -First 15 | ForEach-Object { $_.Current.Name }) -join " | "
        if ($names.Length -gt 200) { $names = $names.Substring(0, 200) + "..." } elseif ($items.Count -gt 15) { $names += " | and $($items.Count - 15) more" }
        "list: $name = $($e.GetCachedPropertyValue($ValP::ValueProperty)) (to choose from: $names)"
      }
      else { $v = "$($e.GetCachedPropertyValue($ValP::ValueProperty))" -replace "\s+", " "; if ($v.Length -gt 120) { $v = $v.Substring(0, 120) }; "field: $name = " + $(if ($v) { $v } else { "(empty)" }) }
    }
  }
} else { "NO_TEXT" }
}
if (-not $Serve) { Read-Front ([EchoFG]::GetForegroundWindow()); exit 0 }
$out = New-Object System.IO.StreamWriter([Console]::OpenStandardOutput(), (New-Object System.Text.UTF8Encoding($false)))
$out.AutoFlush = $true
$in = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), (New-Object System.Text.UTF8Encoding($false)))
$out.WriteLine("ready")
while ($null -ne ($line = $in.ReadLine())) {
  $id, $job = $line -split ' ', 2
  $Error.Clear()
  $front = [EchoFG]::GetForegroundWindow()
  if ($job) {
    if (-not (Test-Path Function:\Invoke-Act)) { . (Join-Path $PSScriptRoot 'pageact.ps1') }
    $text = @(Invoke-Act $front $job) -join "`n"
    $Error.Clear()  # it says itself what went wrong
  } else { $text = @(Read-Front $front) -join "`n" }
  $out.WriteLine("$id $front $($Error.Count) " + [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($text)))
}
