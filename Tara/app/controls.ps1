# Windows PowerShell 5.1. SelfTest uses synthetic data only.
param([string]$Action = 'SelfTest', [string]$Query = '', [long]$TargetHwnd = 0)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

function Find-TaraTab([string[]]$Names, [string]$Text, [int]$Current) {
    $Text = $Text.Trim()
    if (!$Text -or !$Names.Count) { return -1 }
    if ($Text -in @('next', 'previous')) {
        if ($Current -lt 0 -or $Current -ge $Names.Count) { return -1 }
        $step = if ($Text -eq 'next') { 1 } else { -1 }
        return (($Current + $step + $Names.Count) % $Names.Count)
    }
    $found = -1
    for ($i = 0; $i -lt $Names.Count; $i++) {
        if ($Names[$i].IndexOf($Text, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
            if ($found -ge 0) { return -2 }
            $found = $i
        }
    }
    return $found
}

function Initialize-TaraWindowApi {
    Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
public static class TaraWindow {
    public delegate bool Callback(IntPtr h, IntPtr arg);
    [DllImport("user32.dll")] static extern bool EnumWindows(Callback f, IntPtr arg);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out int id);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder buf, int n);
    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr h, int attr, out int value, int size);
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr dc, uint flags);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out Rect r);
    [StructLayout(LayoutKind.Sequential)] struct Rect { public int l,t,r,b; }
    public static bool Visible(IntPtr h) {
        int cloaked;
        return h != IntPtr.Zero && IsWindowVisible(h) && !IsIconic(h) &&
            DwmGetWindowAttribute(h,14,out cloaked,4)==0 && cloaked==0;
    }
    public static int[] Size(IntPtr h) {
        Rect r;
        if (!Visible(h) || h!=GetForegroundWindow() || !GetWindowRect(h,out r))
            throw new InvalidOperationException("The requested window must be visible and in front.");
        return new int[] { r.r-r.l, r.b-r.t };
    }
    public static bool Browser(IntPtr h) {
        int id;
        StringBuilder c=new StringBuilder(128);
        if (!Visible(h) || GetClassName(h,c,c.Capacity)==0 || c.ToString()!="Chrome_WidgetWin_1" ||
            GetWindowThreadProcessId(h,out id)==0) return false;
        try {
            using (Process p=Process.GetProcessById(id)) {
                return p.ProcessName=="chrome" || p.ProcessName=="msedge" || p.ProcessName=="brave";
            }
        } catch (ArgumentException) { return false; }
          catch (System.ComponentModel.Win32Exception) { return false; }
    }
    public static IntPtr[] Browsers() {
        List<IntPtr> result=new List<IntPtr>();
        EnumWindows(delegate(IntPtr h, IntPtr arg) { if (Browser(h)) result.Add(h); return true; },IntPtr.Zero);
        return result.ToArray();
    }
}
'@
}

function Save-TaraWindow([IntPtr]$Window) {
    if ($Window -eq [IntPtr]::Zero) { throw 'Supply the foreground window handle.' }
    Add-Type -AssemblyName System.Drawing
    $size = [TaraWindow]::Size($Window)
    if ($size[0] -le 0 -or $size[1] -le 0 -or [long]$size[0] * $size[1] -gt 36000000) {
        throw 'The requested window size is unsupported.'
    }
    $image = [Drawing.Bitmap]::new($size[0], $size[1])
    try {
        $graphics = [Drawing.Graphics]::FromImage($image)
        try {
            $dc = $graphics.GetHdc()
            try {
                if (![TaraWindow]::PrintWindow($Window, $dc, 2)) { throw 'Window capture failed.' }
            } finally { $graphics.ReleaseHdc($dc) }
        } finally { $graphics.Dispose() }
        $after = [TaraWindow]::Size($Window)
        if ($size[0] -ne $after[0] -or $size[1] -ne $after[1]) { throw 'The window size changed.' }
        $dir = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\Screenshots'))
        $folder = [IO.Directory]::CreateDirectory($dir)
        if ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'A redirected screenshot folder is unsupported.' }
        $file = Join-Path $dir ('Tara-' + [Guid]::NewGuid().ToString('N') + '.png')
        $stream = [IO.File]::Open($file, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
        try { $image.Save($stream, [Drawing.Imaging.ImageFormat]::Png) } finally { $stream.Dispose() }
        return @{ok=$true; message='Window screenshot saved locally.'; path=$file}
    } finally { $image.Dispose() }
}

function Get-TaraTabItems([IntPtr]$Window) {
    # Do not treat webpage widgets with ARIA tab roles as browser tabs.
    $root = [Windows.Automation.AutomationElement]::FromHandle($Window)
    $walker = [Windows.Automation.TreeWalker]::ControlViewWalker
    $stack = [Collections.Generic.Stack[object]]::new()
    $stack.Push($root)
    $budget = 600
    while ($stack.Count) {
        $node = $stack.Pop()
        $type = $node.Current.ControlType
        if ($type -eq [Windows.Automation.ControlType]::Document) { continue }
        if ($type -eq [Windows.Automation.ControlType]::TabItem) {
            $pattern = $node.GetCurrentPattern([Windows.Automation.SelectionItemPattern]::Pattern)
            [pscustomobject]@{Name=$node.Current.Name; Pattern=$pattern; Selected=$pattern.Current.IsSelected}
            continue
        }
        $child = $walker.GetLastChild($node)
        while ($null -ne $child) {
            if ((--$budget) -lt 0) { throw 'Browser controls are too complex to identify tabs safely.' }
            $stack.Push($child)
            $child = $walker.GetPreviousSibling($child)
        }
    }
}

function Invoke-TaraControls {
    if ($Action -eq 'SelfTest') {
        $titles = @('Personal inbox', 'Work inbox', 'Music')
        if ((Find-TaraTab $titles 'MuS' 0) -ne 2 -or (Find-TaraTab $titles 'inbox' 0) -ne -2 -or
            (Find-TaraTab $titles 'unknown' 0) -ne -1 -or (Find-TaraTab $titles 'next' 2) -ne 0 -or
            (Find-TaraTab $titles 'previous' 0) -ne 2) { throw 'Tab matching self-test failed.' }
        return @{ok=$true; message='Five simulated tab checks passed.'}
    }
    if ($Action -notin @('Tabs','SelectTab','Screenshot')) { throw 'Unsupported action.' }
    Initialize-TaraWindowApi
    $target = [IntPtr]::new($TargetHwnd)
    if ($Action -eq 'Screenshot') { return Save-TaraWindow $target }
    Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
    $windows = @([TaraWindow]::Browsers())
    if ($TargetHwnd -ne 0) { $windows = @($windows | Where-Object { $_ -eq $target }) }
    if (!$windows.Count) { throw 'No matching visible Chrome, Brave or Edge window.' }
    if ($Action -eq 'SelectTab' -and $windows.Count -gt 1) {
        $foreground = [TaraWindow]::GetForegroundWindow()
        if ($windows -notcontains $foreground) { throw 'Choose a browser window first.' }
        $windows = @($foreground)
    }
    $tabs = @(foreach ($window in $windows) { Get-TaraTabItems $window })
    $names = [string[]]@(foreach ($tab in $tabs) { $tab.Name })
    if ($Action -eq 'Tabs') { return @{ok=$true; message='Visible browser tab list.'; tabs=$names} }
    $current = @($(for ($i = 0; $i -lt $tabs.Count; $i++) { if ($tabs[$i].Selected) { $i } }))
    if ($current.Count -ne 1) { throw 'Cannot identify a single active tab.' }
    $index = Find-TaraTab $names $Query $current[0]
    if ($index -eq -2) { throw 'Several tabs match. Say more of the title.' }
    if ($index -lt 0) { throw 'No matching tab was found.' }
    if (![TaraWindow]::Browser($windows[0])) { throw 'The browser window changed.' }
    $selection = $tabs[$index].Pattern
    $selection.Select()
    for ($attempt = 0; $attempt -lt 10; $attempt++) {
        if ($selection.Current.IsSelected) { return @{ok=$true; message='Tab selected.'; tabs=@($names[$index])} }
        Start-Sleep -Milliseconds 50
    }
    throw 'Could not verify the tab switch.'
}

try { $result = Invoke-TaraControls }
catch { $result = @{ok=$false; message=$_.Exception.GetBaseException().Message} }
$result | ConvertTo-Json -Compress -Depth 4
if (!$result.ok) { exit 1 }
