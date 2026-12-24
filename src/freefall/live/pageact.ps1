# Echo: two things a screen reader can do in the window in front that a mouse does badly: select exact words, and bring an
# item into view that lies further down a page or list. Used by pagetext.ps1 -Serve (pageact.py asks). Nothing is typed or
# changed here, and nothing is pressed but a tab or a fold-out of the page (Open-Part, folds.py says which).
# Each answer is one line: "ok|no", then fields with tabs between them.
$EP = [System.Windows.Automation.Text.TextPatternRangeEndpoint]
$CH = [System.Windows.Automation.Text.TextUnit]::Character
$DOWN = [System.Windows.Automation.TreeScope]::Descendants
$CTL = [System.Windows.Automation.ControlType]
$TextP = [System.Windows.Automation.TextPattern]::Pattern
function New-Cond($Prop, $Value) { New-Object System.Windows.Automation.PropertyCondition($Prop, $Value) }
# Places are told in parts of the window in front, also when the thing is in the one behind it ($Over, see Invoke-Act).
$Over = $null
function Get-Box($Win) { if ($Over) { $Over } else { $Win.Current.BoundingRectangle } }
function Get-TextOf($El) { $p = $null; if ($El -and $El.TryGetCurrentPattern($TextP, [ref]$p)) { $p } }

# The words in the box that has the keyboard first, then in the page or document, then in any other text box.
# With `told` it selects nothing and says what is selected now.
function Select-Words([IntPtr]$Front, $Ask) {
  $win = $A::FromHandle($Front)
  $places = @()
  $has = $A::FocusedElement
  if ($has -and $has.Current.ProcessId -eq $win.Current.ProcessId -and $has.Current.ControlType -ne $CTL::Document) { $places += $has }
  $places += @($win.FindAll($DOWN, (New-Cond $A::ControlTypeProperty $CTL::Document)) | Where-Object { -not $_.Current.IsOffscreen })
  $places += @($win.FindAll($DOWN, (New-Cond $A::ControlTypeProperty $CTL::Edit)) | Where-Object { -not $_.Current.IsOffscreen -and -not $_.Current.IsPassword } | Select-Object -First 20)
  $any = $false
  foreach ($how in 'None', 'IgnoreCase') {
    foreach ($el in $places) {
      if ($el.Current.IsPassword -or -not ($tp = Get-TextOf $el)) { continue }
      $any = $true
      $found = [regex]::Matches($tp.DocumentRange.GetText(400000), $Ask.find, $how)
      if ($found.Count -lt $Ask.nth) { continue }
      if ($Ask.told) {
        $got = (@($tp.GetSelection()) | ForEach-Object { $_.GetText(400000) }) -join ''
        return "ok`t$($found.Count)`t$([Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($got)))`t$([Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($found[$Ask.nth - 1].Value)))"
      }
      $m = $found[$Ask.nth - 1]
      # FindText is some letters off in Chromium, one for each line before the words: count them instead.
      $r = $tp.DocumentRange.Clone()
      $r.MoveEndpointByRange($EP::End, $r, $EP::Start)
      if ($m.Index) { [void]$r.Move($CH, $m.Index) }
      [void]$r.MoveEndpointByUnit($EP::End, $CH, $m.Length)
      $over = $r.GetText(-1).Length - $m.Length
      if ($over -gt 0) { [void]$r.MoveEndpointByUnit($EP::End, $CH, - $over) }
      # The points of a list are in the text but may not count as steps (2026-12-23: a list's selection began two letters late
      # and ended a line early): both ends are put right by the text before them.
      foreach ($end in @($EP::Start, $m.Index), @($EP::End, ($m.Index + $m.Length))) {
        foreach ($i in 1..5) {
          $before = $tp.DocumentRange.Clone(); $before.MoveEndpointByRange($EP::End, $r, $end[0])
          $off = $end[1] - $before.GetText(-1).Length
          if ($off -eq 0 -or -not $r.MoveEndpointByUnit($end[0], $CH, $off)) { break }
        }
      }
      # A text box inside the page needs the keyboard too, or the next key goes to the page.
      $walk = [System.Windows.Automation.TreeWalker]::ControlViewWalker
      for ($e = $r.GetEnclosingElement(); $e -and $e.Current.ControlType -ne $CTL::Document -and $e.Current.ControlType -ne $CTL::Window; $e = $walk.GetParent($e)) {
        if ($e.Current.IsKeyboardFocusable -and (Get-TextOf $e)) { if (-not $e.Current.HasKeyboardFocus) { $e.SetFocus() }; break }
      }
      # While the keyboard is in the browser's own bar (ctrl+e in a page's editor goes there) a page keeps its old selection:
      # then the page gets the keyboard back, once.
      $got = ''; $back = ''
      foreach ($try in 1, 2) {
        $r.Select()
        try { $r.ScrollIntoView($true) } catch { }
        foreach ($i in 1..8) {
          $got = (@($tp.GetSelection()) | ForEach-Object { $_.GetText(400000) }) -join ''
          if ($got -match '^\s*(?:' + $Ask.find + ')\s*$') { break }
          Start-Sleep -Milliseconds 40
        }
        if ($got -match '^\s*(?:' + $Ask.find + ')\s*$') { break }
        if ($try -eq 1) { try { $el.SetFocus(); $back = 'back'; Start-Sleep -Milliseconds 60 } catch { break } }
      }
      $b64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($got))
      # Editors made of blocks: every line is a text box of its own, and what is marked over several of them is known only to the
      # mouse. "selected, 93 characters", and the button beside went to the line clicked before (2026-12-23).
      $apart = ''
      try {
        $s = $r.Clone(); $s.MoveEndpointByRange($EP::End, $r, $EP::Start); $z = $r.Clone(); $z.MoveEndpointByRange($EP::Start, $r, $EP::End); [void]$z.MoveEndpointByUnit($EP::Start, $CH, -1)
        $boxes = @(foreach ($e in $s.GetEnclosingElement(), $z.GetEnclosingElement()) {
          for (; $e -and $e.Current.ControlType -ne $CTL::Document -and $e.Current.ControlType -ne $CTL::Window; $e = $walk.GetParent($e)) {
            if ($e.Current.IsKeyboardFocusable -and (Get-TextOf $e) -and $e.Current.ControlType -notin $CTL::Hyperlink, $CTL::Button, $CTL::CheckBox, $CTL::ListItem, $CTL::DataItem, $CTL::TreeItem) { $e.GetRuntimeId() -join '.'; break }
          }
        })
        if ($boxes.Count -eq 2 -and $boxes[0] -ne $boxes[1]) { $apart = 'apart' }
      } catch { }
      # Where the words begin and end, for the mouse, when the page did not do it: in ten-thousandths of the window.
      $ends = ''
      if ($apart -or $got -notmatch '^\s*(?:' + $Ask.find + ')\s*$') {
        try {
          $q = @($r.GetBoundingRectangles() | Where-Object { $_.Width -gt 1 -and $_.Height -gt 1 }); $w = Get-Box $win
          if ($q.Count -and $w.Width -gt 0) {
            $a = $q[0]; $z = $q[-1]
            $ends = (@((($a.Left - 2 - $w.Left) / $w.Width), (($a.Top + $a.Height / 2 - $w.Top) / $w.Height), (($z.Right + 1 - $w.Left) / $w.Width), (($z.Top + $z.Height / 2 - $w.Top) / $w.Height)) | ForEach-Object { [int]($_ * 10000) }) -join ' '
          }
        } catch { }
      }
      # What a shortcut would switch off again.
      $has = @()
      $T = [System.Windows.Automation.TextPattern]
      try { $v = $r.GetAttributeValue($T::FontWeightAttribute); if ($v -is [int] -and $v -ge 600) { $has += 'bold' } } catch { }
      try { $v = $r.GetAttributeValue($T::IsItalicAttribute); if ($v -is [bool] -and $v) { $has += 'italic' } } catch { }
      try { $v = $r.GetAttributeValue($T::UnderlineStyleAttribute); if ("$v" -match '^(?:Single|1)$') { $has += 'underlined' } } catch { }
      return "ok`t$($found.Count)`t$b64`t$back`t$ends`t$($has -join ',')`t$apart"
    }
  }
  if ($any) { "no`tmissing" } else { "no`tnotext" }
}

function Get-Scroller($El) {
  $walk = [System.Windows.Automation.TreeWalker]::ControlViewWalker
  for ($e = $El; $e; $e = $walk.GetParent($e)) {
    $p = $null
    if ($e.TryGetCurrentPattern([System.Windows.Automation.ScrollPattern]::Pattern, [ref]$p) -and $p.Current.VerticallyScrollable) { return $e }
  }
}

# Is it out of view? Some programs say of a text far below their window that it is on screen.
function Test-Away($Win, $El, [switch]$Now) {
  $i = if ($Now) { $El.Current } else { $El.Cached }
  if ($i.IsOffscreen) { return $true }
  $q = $i.BoundingRectangle; $box = $Win.Current.BoundingRectangle; $x = $q.Left + $q.Width / 2; $y = $q.Top + $q.Height / 2
  -not ($x -ge $box.Left -and $x -le $box.Right -and $y -ge $box.Top -and $y -le $box.Bottom)
}

# The item itself, or the row it is in, when that can be brought into view.
function Get-Shower($El) {
  $walk = [System.Windows.Automation.TreeWalker]::ControlViewWalker
  $e = $El
  foreach ($i in 1..4) {
    $p = $null
    if (-not $e) { return }
    if ($e.TryGetCurrentPattern([System.Windows.Automation.ScrollItemPattern]::Pattern, [ref]$p)) { return $p }
    $e = $walk.GetParent($e)
  }
}

# Everything in the window that is called so. `also`: words that stand in the same row ("Moonlight Bus" with "Otto & the
# Keys" under it); `part`: from where to where across the window it must lie, in ten-thousandths of its width.
function Find-Named([IntPtr]$Front, $Ask) {
  $win = $A::FromHandle($Front)
  $c = New-Object System.Windows.Automation.CacheRequest
  foreach ($x in $A::NameProperty, $A::ControlTypeProperty, $A::IsOffscreenProperty, $A::BoundingRectangleProperty) { $c.Add($x) }
  $scope = $c.Activate()
  $named = @($Ask.names | ForEach-Object { New-Object System.Windows.Automation.PropertyCondition($A::NameProperty, $_, [System.Windows.Automation.PropertyConditionFlags]::IgnoreCase) })
  $cond = if ($named.Count -gt 1) { New-Object System.Windows.Automation.OrCondition($named) } else { $named[0] }
  $all = @($win.FindAll($DOWN, $cond) | Where-Object { $_.Cached.BoundingRectangle.Width -gt 0 -and $_.Cached.BoundingRectangle.Height -gt 0 })
  if ($Ask.part -and $all.Count) {
    $box = Get-Box $win
    $x0 = $box.Left + $box.Width * $Ask.part[0] / 10000; $x1 = $box.Left + $box.Width * $Ask.part[1] / 10000
    $all = @($all | Where-Object { $m = $_.Cached.BoundingRectangle; ($m.Left + $m.Width / 2) -ge $x0 -and ($m.Left + $m.Width / 2) -le $x1 })
  }
  if ($Ask.also -and $all.Count) {
    $said = [regex]::new('(?<!\w)' + [regex]::Escape($Ask.also) + '(?!\w)', 'IgnoreCase')
    $near = @($win.FindAll($DOWN, (New-Cond $A::IsControlElementProperty $true)) | Where-Object { $_.Cached.Name -and $_.Cached.Name.Length -le 300 -and $said.IsMatch($_.Cached.Name) } | ForEach-Object { $_.Cached.BoundingRectangle })
    $far = @($all | ForEach-Object {
        $r = $_.Cached.BoundingRectangle; $best = 1e9
        foreach ($q in $near) { $d = [math]::Abs($q.Top + $q.Height / 2 - $r.Top - $r.Height / 2); if ($d -lt $best -and ($q.Left -le $r.Right + 40 -or $d -le $r.Height / 2)) { $best = $d } }
        if ($best -le 1.6 * [math]::Max($r.Height, 12)) { $best } else { 1e9 } })
    $least = ($far | Measure-Object -Minimum).Minimum
    $all = @(for ($i = 0; $i -lt $all.Count; $i++) { if ($least -lt 1e9 -and $far[$i] -le $least + 4) { $all[$i] } })
  }
  $scope.Dispose()
  , $all
}

# "ok here" it is on screen already; "ok shown" it was brought into view; "no missing"; "no many N" which one is not clear.
# `force`: also when it is on screen, for the edge of a list may cut it; `any`: the first one when there are several.
function Show-Named([IntPtr]$Front, $Ask) {
  $all = @(Find-Named $Front $Ask)
  if ($all.Count -eq 1 -and $all[0] -is [array]) { $all = $all[0] }
  if (-not $all.Count) { return "no`tmissing" }
  $win = $A::FromHandle($Front)
  $seen = @($all | Where-Object { -not (Test-Away $win $_) })
  if ($seen.Count) {
    if ($Ask.force) {
      if (-not ($p = Get-Shower $seen[0])) { return "no`tfixed" }
      $p.ScrollIntoView(); return "ok`tshown"
    }
    return "ok`there"
  }
  # A link and the words in it are one thing.
  $first = $all[0].Cached.BoundingRectangle
  $else = @($all | Where-Object { $q = $_.Cached.BoundingRectangle; -not ($first.Contains($q) -or $q.Contains($first)) })
  if ($else.Count -and -not $Ask.any) { return "no`tmany`t$($else.Count + 1)" }
  if (-not ($p = Get-Shower $all[0])) { return "no`tfixed" }
  $p.ScrollIntoView()
  foreach ($i in 1..10) { if (-not (Test-Away $win $all[0] -Now)) { return "ok`tshown" }; Start-Sleep -Milliseconds 30 }
  "no`thidden"
}

# Where everything of that name lies, a field each: left, top, right, bottom in ten-thousandths of the window, 1 when it is out of view.
function Get-Places([IntPtr]$Front, $Ask) {
  $all = @(Find-Named $Front $Ask)
  if ($all.Count -eq 1 -and $all[0] -is [array]) { $all = $all[0] }
  if (-not $all.Count) { return "no`tmissing" }
  $win = $A::FromHandle($Front)
  $box = Get-Box $win
  $said = @('ok')
  foreach ($e in @($all | Select-Object -First 20)) {
    $q = $e.Cached.BoundingRectangle
    $n = @((($q.Left - $box.Left) / $box.Width), (($q.Top - $box.Top) / $box.Height), (($q.Right - $box.Left) / $box.Width), (($q.Bottom - $box.Top) / $box.Height)) | ForEach-Object { [long]($_ * 10000) }
    $said += "$($n -join ' ') $([int](Test-Away $win $e))"
  }
  $said -join "`t"
}

# How many wheel notches the list around this item is high (a notch is 100 pixels at 100 %).
function Get-Notches([IntPtr]$Front, $Ask) {
  $win = $A::FromHandle($Front)
  $el = $win.FindFirst($DOWN, (New-Object System.Windows.Automation.AndCondition((New-Object System.Windows.Automation.PropertyCondition($A::NameProperty, $Ask.names[0], [System.Windows.Automation.PropertyConditionFlags]::IgnoreCase)), (New-Cond $A::IsOffscreenProperty $false))))
  $box = if ($el) { Get-Scroller $el }
  if (-not $box) { return "no`tmissing" }
  "ok`t$([math]::Round($box.Current.BoundingRectangle.Height / [EchoFG]::GetDpiForWindow($Front) * 0.96, 2).ToString([cultureinfo]::InvariantCulture))"
}

# Every part on screen that scrolls this way, a field each: left, top, right, bottom in ten-thousandths of the window, 1 for
# a page and 0 for a list or pane, how many pixels it can still go that way, how many it goes in all, how many wheel notches it is high.
function Get-Areas([IntPtr]$Front, $Ask) {
  $win = $A::FromHandle($Front)
  $S = [System.Windows.Automation.ScrollPattern]
  $side = $Ask.way -in 'left', 'right'
  if ($side) { $can = $S::HorizontallyScrollableProperty; $at = $S::HorizontalScrollPercentProperty; $view = $S::HorizontalViewSizeProperty }
  else { $can = $S::VerticallyScrollableProperty; $at = $S::VerticalScrollPercentProperty; $view = $S::VerticalViewSizeProperty }
  $c = New-Object System.Windows.Automation.CacheRequest
  foreach ($x in $A::ControlTypeProperty, $A::IsOffscreenProperty, $A::BoundingRectangleProperty, $can, $at, $view) { $c.Add($x) }
  $box = $win.Current.BoundingRectangle; $dpi = [EchoFG]::GetDpiForWindow($Front)
  $Rect = $box.GetType()
  $scope = $c.Activate()
  $all = $win.FindAll([System.Windows.Automation.TreeScope]::Subtree, (New-Cond $A::IsScrollPatternAvailableProperty $true))
  $scope.Dispose()
  $said = @('ok')
  foreach ($e in $all) {
    if ($e.Cached.IsOffscreen -or $e.GetCachedPropertyValue($can) -ne $true) { continue }
    $r = $e.Cached.BoundingRectangle
    $q = $Rect::Intersect($r, $box)
    if ($q.IsEmpty -or $q.Width -lt 1 -or $q.Height -lt 1) { continue }
    $p = [double]$e.GetCachedPropertyValue($at); $v = [double]$e.GetCachedPropertyValue($view)
    $long = if ($side) { $r.Width } else { $r.Height }
    # Without a size of the view only the ends are known.
    $whole = if ($v -gt 0 -and $v -lt 100) { $long * (100 / $v - 1) } else { 1000 }
    if ($p -lt 0) { $p = 0 }
    $left = $whole * $(if ($Ask.way -in 'down', 'right') { 100 - $p } else { $p }) / 100
    $of = Get-Box $win
    $n = @((($q.Left - $of.Left) / $of.Width), (($q.Top - $of.Top) / $of.Height), (($q.Right - $of.Left) / $of.Width), (($q.Bottom - $of.Top) / $of.Height)) | ForEach-Object { [int]($_ * 10000) }
    $said += "$($n -join ' ') $([int]($e.Cached.ControlType -eq $CTL::Document)) $([int][math]::Min($left, 1000000)) $([int][math]::Min($whole, 1000000)) $(($q.Height / $dpi * 0.96).ToString('0.00', [cultureinfo]::InvariantCulture))"
    if ($said.Count -gt 40) { break }
  }
  $said -join "`t"
}

# The page's tabs, and what is folded up in it. The browser's own tabs are outside of its document.
function Find-Parts([IntPtr]$Front) {
  $win = $A::FromHandle($Front)
  $doc = $win.FindFirst($DOWN, (New-Cond $A::ControlTypeProperty $CTL::Document))
  if (-not $doc) { return }
  $FoldP = [System.Windows.Automation.ExpandCollapsePattern]; $PickP = [System.Windows.Automation.SelectionItemPattern]
  $c = New-Object System.Windows.Automation.CacheRequest
  foreach ($x in $A::NameProperty, $A::ControlTypeProperty, $A::LocalizedControlTypeProperty, $A::RuntimeIdProperty, $A::BoundingRectangleProperty, $A::IsEnabledProperty,
    $A::IsSelectionItemPatternAvailableProperty, $A::IsInvokePatternAvailableProperty, $FoldP::ExpandCollapseStateProperty, $PickP::IsSelectedProperty) { $c.Add($x) }
  $scope = $c.Activate()
  $all = @($doc.FindAll($DOWN, (New-Object System.Windows.Automation.OrCondition((New-Cond $A::ControlTypeProperty $CTL::TabItem), (New-Cond $FoldP::ExpandCollapseStateProperty ([System.Windows.Automation.ExpandCollapseState]::Collapsed))))) | Select-Object -First 150)
  $scope.Dispose()
  $doc; $all
}

# A field each, its parts with U+001F between them: tab or fold, id, id of what holds it, type, what the program calls the
# type, 1 when it is the open tab, left, top, width, height in ten-thousandths of the page, how it can be opened, name.
function Get-Parts([IntPtr]$Front) {
  $doc, $all = Find-Parts $Front
  if (-not $doc) { return "no`tnodocument" }
  $FoldP = [System.Windows.Automation.ExpandCollapsePattern]; $PickP = [System.Windows.Automation.SelectionItemPattern]
  $walk = [System.Windows.Automation.TreeWalker]::ControlViewWalker
  $box = $doc.Current.BoundingRectangle
  $said = @('ok')
  foreach ($e in $all) {
    $q = $e.Cached.BoundingRectangle
    $name = ($e.Cached.Name -replace '\s+', ' ').Trim()
    if (-not $e.Cached.IsEnabled -or $q.IsEmpty -or $q.Width -lt 1 -or $q.Height -lt 1 -or $box.Width -lt 1 -or $box.Height -lt 1 -or -not $name) { continue }
    if ($name.Length -gt 120) { $name = $name.Substring(0, 120) }
    $tab = $e.Cached.ControlType -eq $CTL::TabItem
    $holder = if ($tab) { $p = $walk.GetParent($e); if ($p) { $p.GetRuntimeId() -join '.' } }
    $how = @(if ($tab) {
        if ($e.GetCachedPropertyValue($A::IsSelectionItemPatternAvailableProperty) -eq $true) { 'select' }
        if ($e.GetCachedPropertyValue($A::IsInvokePatternAvailableProperty) -eq $true) { 'invoke' }
      } else { 'expand' }) -join ' '
    $at = @((($q.Left - $box.Left) / $box.Width), (($q.Top - $box.Top) / $box.Height), ($q.Width / $box.Width), ($q.Height / $box.Height)) | ForEach-Object { [long]($_ * 10000) }
    $said += @($(if ($tab) { 'tab' } else { 'fold' }), ($e.GetCachedPropertyValue($A::RuntimeIdProperty) -join '.'), $holder, ($e.Cached.ControlType.ProgrammaticName -replace '^ControlType\.', ''),
      ($e.Cached.LocalizedControlType -replace '\s+', ' '), [int]($e.GetCachedPropertyValue($PickP::IsSelectedProperty) -eq $true), $at[0], $at[1], $at[2], $at[3], $how, $name) -join [string][char]31
  }
  $said -join "`t"
}

# One of them is opened, without the mouse. Only a tab is selected or pressed, and only what is folded up is unfolded.
function Open-Part([IntPtr]$Front, $Ask) {
  $doc, $all = Find-Parts $Front
  $e = $all | Where-Object { ($_.GetCachedPropertyValue($A::RuntimeIdProperty) -join '.') -eq $Ask.id } | Select-Object -First 1
  if (-not $e) { return "no`tmissing" }
  $name = ($e.Cached.Name -replace '\s+', ' ').Trim()
  if (-not $e.Cached.IsEnabled -or -not $name.StartsWith($Ask.name)) { return "no`tother" }
  $tab = $e.Cached.ControlType -eq $CTL::TabItem
  $p = $null
  if ($Ask.how -eq 'select' -and $tab -and $e.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$p)) { $p.Select() }
  elseif ($Ask.how -eq 'invoke' -and $tab -and $e.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$p)) { $p.Invoke() }
  elseif ($Ask.how -eq 'expand' -and -not $tab -and $e.TryGetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern, [ref]$p)) { $p.Expand() }
  else { return "no`tcannot" }
  'ok'
}

function Invoke-One([IntPtr]$Front, $ask) {
  switch ($ask.do) {
    'select' { Select-Words $Front $ask }
    'show' { Show-Named $Front $ask }
    'places' { Get-Places $Front $ask }
    'notches' { Get-Notches $Front $ask }
    'areas' { Get-Areas $Front $ask }
    'parts' { Get-Parts $Front }
    'open' { Open-Part $Front $ask }
  }
}

function Invoke-Act([IntPtr]$Front, [string]$Asked) {
  try {
    $ask = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Asked)) | ConvertFrom-Json
    if ([long]$Front -ne [long]$ask.window) { return "no`twindow" }
    $said = Invoke-One $Front $ask
    # Nothing of that in a small window that has the keyboard (a find bar): then in the one it belongs to. A bare "ok" is
    # "nothing scrolls here" from Get-Areas only: from Open-Part it says that the tab was opened.
    if (("$said" -match '^no\t(?:missing|notext|nodocument)$' -or ($ask.do -eq 'areas' -and "$said" -eq 'ok')) -and ($behind = Get-Behind $Front)) {
      $Over = $A::FromHandle($Front).Current.BoundingRectangle
      $said = Invoke-One $behind $ask
    }
    $said
  } catch { "no`terror`t$($_.Exception.GetType().Name)" }
}
