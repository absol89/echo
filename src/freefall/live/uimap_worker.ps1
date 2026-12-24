# Echo's map explorer: reads the controls of given windows through UI Automation, and uses one control's own pattern
# (open or close a menu, select a tab, invoke). No mouse, no keyboard. One request a line on stdin, one JSON line back.
# It decides nothing: uimap_rules.py does. Before it acts it makes sure that the control is still the one it was asked
# for, that it belongs to the app, and that the user has not touched the mouse or the keyboard since.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, WindowsBase
Add-Type -ReferencedAssemblies UIAutomationClient, UIAutomationTypes, WindowsBase -TypeDefinition @"
using System; using System.Collections.Generic; using System.Runtime.InteropServices; using System.Text; using System.Threading;
using System.Windows.Automation;
public static class EchoMap {
  [StructLayout(LayoutKind.Sequential)] struct LII { public uint size; public uint time; }
  [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LII i);
  const int MaxNodes = 4000, MaxDepth = 60, MaxRows = 150;
  static List<AutomationElement> refs = new List<AutomationElement>();
  static HashSet<int> pids = new HashSet<int>();
  static StringBuilder o; static int nodes; static bool webUi;

  static uint LastInput() { var i = new LII(); i.size = (uint)Marshal.SizeOf(i); GetLastInputInfo(ref i); return i.time; }
  static void Str(string s) {
    o.Append('"'); if (s == null) s = ""; if (s.Length > 200) s = s.Substring(0, 200);
    foreach (char c in s) { if (c == '"' || c == '\\') o.Append('\\').Append(c); else if (c < 32 || c > 126) o.Append("\\u").Append(((int)c).ToString("x4")); else o.Append(c); }
    o.Append('"');
  }
  static string Role(ControlType t) { string n = t.ProgrammaticName; return n.Substring(n.IndexOf('.') + 1).ToLowerInvariant(); }
  static bool Flag(AutomationElement e, AutomationProperty p) { object v = e.GetCachedPropertyValue(p); return v is bool && (bool)v; }

  static readonly AutomationProperty[] Wanted = { AutomationElement.NameProperty, AutomationElement.AutomationIdProperty, AutomationElement.ClassNameProperty,
    AutomationElement.ControlTypeProperty, AutomationElement.IsEnabledProperty, AutomationElement.IsOffscreenProperty, AutomationElement.IsPasswordProperty,
    AutomationElement.ProcessIdProperty, AutomationElement.HelpTextProperty, AutomationElement.AcceleratorKeyProperty,
    AutomationElement.IsExpandCollapsePatternAvailableProperty, AutomationElement.IsSelectionItemPatternAvailableProperty, AutomationElement.IsInvokePatternAvailableProperty,
    AutomationElement.IsTogglePatternAvailableProperty, AutomationElement.IsValuePatternAvailableProperty,
    ExpandCollapsePattern.ExpandCollapseStateProperty, SelectionItemPattern.IsSelectedProperty };

  public static string Read(string[] hwnds, string[] allowed, bool web) {
    refs.Clear(); pids.Clear(); foreach (var p in allowed) pids.Add(int.Parse(p)); webUi = web; nodes = 0;
    o = new StringBuilder("{\"els\":[");
    var req = new CacheRequest(); foreach (var p in Wanted) req.Add(p);
    req.TreeScope = TreeScope.Subtree; req.TreeFilter = Automation.ControlViewCondition; req.AutomationElementMode = AutomationElementMode.Full;
    foreach (var h in hwnds) {
      try { Walk(AutomationElement.FromHandle(new IntPtr(long.Parse(h))).GetUpdatedCache(req), h, new List<string>(), "", false, 0); }
      catch (ElementNotAvailableException) { }
    }
    return o.Append("],\"cut\":").Append(nodes >= MaxNodes ? "true" : "false").Append("}").ToString();
  }

  static void Walk(AutomationElement e, string win, List<string> path, string parent, bool inDoc, int depth) {
    if (nodes++ >= MaxNodes || depth > MaxDepth) return;
    var c = e.Cached; string role = Role(c.ControlType);
    if (role == "titlebar") return;
    if (depth > 0 && pids.Contains(c.ProcessId)) {
      if (refs.Count > 0) o.Append(',');
      o.Append("{\"ref\":").Append(refs.Count).Append(",\"win\":").Append(win).Append(",\"role\":"); Str(role);
      o.Append(",\"name\":"); Str(c.Name); o.Append(",\"id\":"); Str(c.AutomationId); o.Append(",\"cls\":"); Str(c.ClassName); o.Append(",\"parent\":"); Str(parent);
      o.Append(",\"accel\":"); Str(c.AcceleratorKey); o.Append(",\"help\":"); Str(c.HelpText);
      o.Append(",\"path\":["); for (int i = 0; i < path.Count; i++) { if (i > 0) o.Append(','); Str(path[i]); }
      o.Append("],\"patterns\":\"");
      if (Flag(e, AutomationElement.IsExpandCollapsePatternAvailableProperty)) o.Append("expand ");
      if (Flag(e, AutomationElement.IsSelectionItemPatternAvailableProperty)) o.Append("select ");
      if (Flag(e, AutomationElement.IsInvokePatternAvailableProperty)) o.Append("invoke ");
      if (Flag(e, AutomationElement.IsTogglePatternAvailableProperty)) o.Append("toggle ");
      if (Flag(e, AutomationElement.IsValuePatternAvailableProperty)) o.Append("value ");
      object st = e.GetCachedPropertyValue(ExpandCollapsePattern.ExpandCollapseStateProperty);
      string state = st is ExpandCollapseState ? ((ExpandCollapseState)st == ExpandCollapseState.LeafNode ? "leaf" : (ExpandCollapseState)st == ExpandCollapseState.Collapsed ? "collapsed" : "expanded") : "";
      o.Append("\",\"state\":\"").Append(state).Append("\",\"flags\":\"");
      if (Flag(e, SelectionItemPattern.IsSelectedProperty)) o.Append("selected ");
      if (!c.IsEnabled) o.Append("disabled "); if (c.IsOffscreen) o.Append("offscreen "); if (c.IsPassword) o.Append("password "); if (inDoc) o.Append("document ");
      o.Append("\"}"); refs.Add(e);
    }
    if (role == "document" && !webUi) return;  // what the user wrote or reads
    if (role == "document") inDoc = true;
    string id = c.AutomationId; if (id.Length > 0) { path = new List<string>(path); path.Add(id); }
    AutomationElementCollection kids; try { kids = e.CachedChildren; } catch (InvalidOperationException) { return; }
    bool rows = role == "list" || role == "datagrid" || role == "table" || role == "tree"; int n = 0;
    foreach (AutomationElement k in kids) { if (rows && n++ >= MaxRows) break; Walk(k, win, path, role, inDoc, depth + 1); }
  }

  public static string Act(int i, string how, uint input, string role, string name, string id) {
    if (i < 0 || i >= refs.Count) return "no such control";
    var e = refs[i]; string said = null;
    // Some programs answer only once the window they opened is closed again: do not wait for that.
    var t = new Thread(() => { try { said = Do(e, how, input, role, name, id); } catch (Exception x) { said = x.GetType().Name; } });
    t.IsBackground = true; t.SetApartmentState(ApartmentState.MTA); t.Start();
    return t.Join(3000) ? said : "ok";
  }
  static string Do(AutomationElement e, string how, uint input, string role, string name, string id) {
    var c = e.Current;
    string now = c.Name ?? ""; if (now.Length > 200) now = now.Substring(0, 200);
    if (Role(c.ControlType) != role || now != name || (c.AutomationId ?? "") != id) return "it is another control now";
    if (!pids.Contains(c.ProcessId)) return "not this app";
    if (!c.IsEnabled || c.IsPassword) return "not usable";
    object p;
    if (how == "expand" || how == "collapse") {
      if (!e.TryGetCurrentPattern(ExpandCollapsePattern.Pattern, out p)) return "no pattern";
      if (LastInput() != input) return "user"; if (how == "expand") ((ExpandCollapsePattern)p).Expand(); else ((ExpandCollapsePattern)p).Collapse();
    } else if (how == "select") {
      if (!e.TryGetCurrentPattern(SelectionItemPattern.Pattern, out p)) return "no pattern";
      if (LastInput() != input) return "user"; ((SelectionItemPattern)p).Select();
    } else if (how == "invoke") {
      if (e.TryGetCurrentPattern(TogglePattern.Pattern, out p)) return "a switch";
      if (!e.TryGetCurrentPattern(InvokePattern.Pattern, out p)) return "no pattern";
      if (LastInput() != input) return "user"; ((InvokePattern)p).Invoke();
    } else return "unknown way";
    return "ok";
  }
}
"@
[Console]::Out.WriteLine('{"ready":true}')
$in = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), (New-Object System.Text.UTF8Encoding($false)))
while ($null -ne ($line = $in.ReadLine())) {
  try {
    $q = $line | ConvertFrom-Json
    if ($q.cmd -eq 'read') { [Console]::Out.WriteLine([EchoMap]::Read([string[]]$q.wins, [string[]]$q.pids, [bool]$q.web)) }
    elseif ($q.cmd -eq 'act') { [Console]::Out.WriteLine((@{ said = [EchoMap]::Act([int]$q.ref, $q.how, [uint32]$q.input, $q.role, $q.name, $q.id) } | ConvertTo-Json -Compress)) }
    else { break }
  } catch { [Console]::Out.WriteLine((@{ error = "$($_.Exception.GetType().Name): $($_.Exception.Message)" } | ConvertTo-Json -Compress)) }
}
