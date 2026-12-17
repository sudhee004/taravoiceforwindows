# Windows PowerShell 5.1. No window access unless explicitly requested.
param([string]$Action = 'SelfTest', [long]$TargetHwnd = 0, [string]$Query = '')
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

function Select-TaraMenu([object[]]$Rows, [string]$Label) {
    $allowed = @('Settings', 'File', 'Home', 'New Tab', 'Help', 'View')
    if ($allowed -inotcontains $Label) { throw 'This action is outside the permitted menu list.' }
    $matches = @($Rows | Where-Object { [string]::Equals($_.name, $Label, [StringComparison]::OrdinalIgnoreCase) })
    if ($matches.Count -eq 0) { throw 'That named control is not visible.' }
    if ($matches.Count -ne 1) { throw 'Several controls have that name. No action taken.' }
    if ($matches[0].kind -notin @('MenuItem', 'Button')) { throw 'Only named menus and buttons can be invoked.' }
    return $matches[0]
}

function Test-TaraMenu {
    $items = @(
        [pscustomobject]@{name='Settings'; kind='Button'; id=1},
        [pscustomobject]@{name='File'; kind='MenuItem'; id=2},
        [pscustomobject]@{name='File'; kind='MenuItem'; id=3},
        [pscustomobject]@{name='Delete'; kind='Button'; id=4},
        [pscustomobject]@{name='View'; kind='Hyperlink'; id=5}
    )
    if ((Select-TaraMenu $items 'settings').id -ne 1) { throw 'Synthetic control match failed.' }
    foreach ($queryText in @('File', 'Delete', 'View', 'Set', 'Home', '*')) {
        $refused = $false
        try { $null = Select-TaraMenu $items $queryText } catch { $refused = $true }
        if (!$refused) { throw 'Synthetic control refusal failed.' }
    }
    return @{ok=$true; message='Seven synthetic control matching checks passed.'; items=@()}
}

function Initialize-TaraInspection {
    Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class TaraInspect {
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] static extern int GetSystemMetrics(int n);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out Rect r);
    [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr value);
    [StructLayout(LayoutKind.Sequential)] struct Rect { public int l,t,r,b; }
    public static int[] Bounds(IntPtr h) {
        Rect r;
        if (h==IntPtr.Zero || h!=GetForegroundWindow() || !IsWindowVisible(h) ||
            IsIconic(h) || !GetWindowRect(h,out r)) return null;
        int x=GetSystemMetrics(76), y=GetSystemMetrics(77);
        return new int[] {Math.Max(x,r.l),Math.Max(y,r.t),
            Math.Min(x+GetSystemMetrics(78),r.r),Math.Min(y+GetSystemMetrics(79),r.b)};
    }
}
'@
}

function Get-TaraVisibleControls([IntPtr]$Window, [bool]$FullScan) {
    $bounds = [TaraInspect]::Bounds($Window)
    if (!$bounds) { throw 'The requested window must be visible and in front.' }
    $root = [Windows.Automation.AutomationElement]::FromHandle($Window)
    # Raw view keeps ancestor checks intact even for non-control containers.
    $walker = [Windows.Automation.TreeWalker]::RawViewWalker
    $stack = [Collections.Generic.Stack[object]]::new()
    $stack.Push($root)
    $names = @('Button','CheckBox','MenuItem','RadioButton','TabItem','SplitButton','Hyperlink')
    $budget = 1200
    $count = 0
    while ($stack.Count) {
        $node = $stack.Pop()
        $state = $node.Current
        if ($state.IsPassword) { continue }
        $kind = $state.ControlType.ProgrammaticName.Replace('ControlType.', '')
        # No reads of ValuePattern, text ranges, password fields or their children.
        if ($kind -in @('Edit','ComboBox','Text','Document')) { continue }
        if ($kind -in $names -and $state.IsEnabled -and !$state.IsOffscreen) {
            $rect = $state.BoundingRectangle
            if (!$rect.IsEmpty) {
                $left = [Math]::Max([double]$bounds[0], $rect.Left)
                $top = [Math]::Max([double]$bounds[1], $rect.Top)
                $right = [Math]::Min([double]$bounds[2], $rect.Right)
                $bottom = [Math]::Min([double]$bounds[3], $rect.Bottom)
                if ($right - $left -ge 1 -and $bottom - $top -ge 1) {
                    $label = [string]$state.Name
                    if (![string]::IsNullOrWhiteSpace($label) -and $label.Length -le 120) {
                        $count++
                        [pscustomobject]@{id=$count; name=$label; kind=$kind; x=[int]$left; y=[int]$top;
                            width=[int]($right-$left); height=[int]($bottom-$top); node=$node}
                        if (!$FullScan -and $count -ge 45) { return }
                    }
                }
            }
        }
        $child = $walker.GetLastChild($node)
        while ($null -ne $child) {
            if ((--$budget) -lt 0) {
                if ($FullScan) { throw 'Cannot verify a unique control in this complex window.' }
                return
            }
            $stack.Push($child)
            $child = $walker.GetPreviousSibling($child)
        }
    }
}

function Invoke-TaraInspection {
    if ($Action -eq 'SelfTest') { return Test-TaraMenu }
    if ($Action -notin @('Inspect', 'Invoke')) { throw 'Unsupported inspection action.' }
    if ($TargetHwnd -le 0) { throw 'A foreground window handle is required.' }
    Initialize-TaraInspection
    $window = [IntPtr]::new($TargetHwnd)
    $oldDpi = [TaraInspect]::SetThreadDpiAwarenessContext([IntPtr]::new(-4))
    try {
        $rows = @(Get-TaraVisibleControls $window ($Action -eq 'Invoke'))
        if (![TaraInspect]::Bounds($window)) { throw 'The window changed. Please try again.' }
        if ($Action -eq 'Inspect') {
            $public = @($rows | Select-Object id,name,kind,x,y,width,height)
            return @{ok=$true; message='Named controls in the foreground window.'; items=$public}
        }
        $choice = Select-TaraMenu $rows $Query
        $pattern = $null
        if (!$choice.node.TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) {
            throw 'This control does not support direct invocation.'
        }
        $state = $choice.node.Current
        if ($state.IsPassword -or $state.IsOffscreen -or !$state.IsEnabled -or
            $state.Name -cne $choice.name -or $state.ControlType.ProgrammaticName -cne ('ControlType.'+$choice.kind) -or
            ![TaraInspect]::Bounds($window)) { throw 'The control or foreground window changed.' }
        $pattern.Invoke()
        return @{ok=$true; message='The named control received the request. Check the resulting window.'; items=@()}
    } finally {
        if ($oldDpi -ne [IntPtr]::Zero) { $null = [TaraInspect]::SetThreadDpiAwarenessContext($oldDpi) }
    }
}

try { $result = Invoke-TaraInspection }
catch {
    $reason = 'The requested window or control is unavailable.'
    if ($_.Exception -is [Management.Automation.RuntimeException] -and $_.Exception.ErrorRecord.FullyQualifiedErrorId -eq $_.Exception.Message) {
        $reason = $_.Exception.Message
    }
    $result = @{ok=$false; message=$reason; items=@()}
}
$result | ConvertTo-Json -Compress -Depth 4
if (!$result.ok) { exit 1 }
