param([string]$InstallerPath)
$ErrorActionPreference = 'Stop'
$desktopRoot = Split-Path $PSScriptRoot -Parent
$repoRoot = Split-Path (Split-Path $desktopRoot -Parent) -Parent
$version = (Get-Content (Join-Path $desktopRoot 'package.json') -Raw | ConvertFrom-Json).version
$installer = if ($InstallerPath) { [IO.Path]::GetFullPath($InstallerPath) } else { Join-Path $repoRoot "dist/windows/AI-Group-$version-Windows-x64-Setup.exe" }
$testRoot = Join-Path $desktopRoot ('.test-data/installer-picker-' + [Guid]::NewGuid().ToString('N'))
$initial = Join-Path $testRoot 'Original'
$selected = Join-Path $testRoot ('Chosen location ' + [char]0x5E94 + [char]0x7528)
New-Item -ItemType Directory -Path $selected | Out-Null
$framework = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/WPF'
Add-Type -Path (Join-Path $framework 'UIAutomationClient.dll')
Add-Type -Path (Join-Path $framework 'UIAutomationTypes.dll')
Add-Type -ReferencedAssemblies @('System.dll', 'System.Core.dll', (Join-Path $framework 'UIAutomationClient.dll'), (Join-Path $framework 'UIAutomationTypes.dll'), (Join-Path $framework 'WindowsBase.dll')) -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Windows.Automation;
public static class InstallerPickerDriver {
    public static Task Invoke(AutomationElement element) {
        return Task.Run(() => ((InvokePattern)element.GetCurrentPattern(InvokePattern.Pattern)).Invoke());
    }
    [DllImport("user32.dll")]
    static extern bool PostMessage(IntPtr handle, int message, IntPtr parameter, IntPtr value);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr SendMessage(IntPtr handle, int message, IntPtr parameter, string value);
    public static void SetNativeText(int handle, string value) {
        SendMessage(new IntPtr(handle), 0xC, IntPtr.Zero, value);
    }
    [DllImport("user32.dll")]
    public static extern bool IsWindow(IntPtr handle);
    public static void ClickNativeButton(int handle) {
        if (!PostMessage(new IntPtr(handle), 0xF5, IntPtr.Zero, IntPtr.Zero)) throw new InvalidOperationException("Cannot click native dialog button");
    }
}
'@
function Find-Control($Root, [string]$Id) {
    return $Root.FindFirst([System.Windows.Automation.TreeScope]::Descendants,
        [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::AutomationIdProperty, $Id))
}
function Wait-Dialog([int]$ProcessId, $Window) {
    $deadline = [DateTime]::UtcNow.AddSeconds(15)
    do {
        $condition = [System.Windows.Automation.AndCondition]::new(
            [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ProcessIdProperty, $ProcessId),
            [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ClassNameProperty, '#32770'))
        $dialog = [System.Windows.Automation.AutomationElement]::RootElement.FindFirst([System.Windows.Automation.TreeScope]::Children, $condition)
        if (-not $dialog) { $dialog = $Window.FindFirst([System.Windows.Automation.TreeScope]::Descendants, $condition) }
        if ($dialog) { return $dialog }
        Start-Sleep -Milliseconds 100
    } while ([DateTime]::UtcNow -lt $deadline)
    $errorDetail = Find-Control $Window 'ErrorDetail'
    $detail = if ($errorDetail) { $errorDetail.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value } else { '' }
    throw "Native folder picker did not open. $detail"
}
function Read-Path($Window) {
    $deadline = [DateTime]::UtcNow.AddSeconds(8)
    do {
        $element = Find-Control $Window 'InstallPath'
        if ($element) { break }
        Start-Sleep -Milliseconds 100
    } while ([DateTime]::UtcNow -lt $deadline)
    if (-not $element) { throw "InstallPath was not available in window '$($Window.Current.ClassName)'" }
    return $element.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value
}
function Wait-DialogClosed([int]$Handle) {
    $deadline = [DateTime]::UtcNow.AddSeconds(10)
    while ([InstallerPickerDriver]::IsWindow([IntPtr]$Handle)) {
        if ([DateTime]::UtcNow -ge $deadline) { throw 'Native folder picker did not close' }
        Start-Sleep -Milliseconds 100
    }
}
function Complete-Action($Action) {
    try { if (-not $Action.Wait(10000)) { throw 'Installer UI action timed out' } }
    catch {
        $failure = $_.Exception
        while ($failure.InnerException) { $failure = $failure.InnerException }
        throw $failure
    }
}
$process = Start-Process -FilePath $installer -ArgumentList @('--target', ('"' + $initial + '"'), '--no-register', '--no-shortcuts') -WindowStyle Hidden -PassThru
$phase = 'opening installer'
try {
    $deadline = [DateTime]::UtcNow.AddSeconds(15)
    do {
        Start-Sleep -Milliseconds 100
        $process.Refresh()
    } while (-not $process.HasExited -and $process.MainWindowHandle -eq 0 -and [DateTime]::UtcNow -lt $deadline)
    if ($process.HasExited -or $process.MainWindowHandle -eq 0) { throw 'Installer window did not open' }
    $window = [System.Windows.Automation.AutomationElement]::FromHandle($process.MainWindowHandle)
    if ((Read-Path $window) -ne $initial) { throw 'Initial install path was changed' }

    $phase = 'cancelling folder selection'
    $open = [InstallerPickerDriver]::Invoke((Find-Control $window 'BrowseButton'))
    $dialog = Wait-Dialog $process.Id $window
    $dialogHandle = $dialog.Current.NativeWindowHandle
    [InstallerPickerDriver]::ClickNativeButton((Find-Control $dialog '2').Current.NativeWindowHandle)
    Wait-DialogClosed $dialogHandle
    Complete-Action $open
    if ((Read-Path $window) -ne $initial) { throw 'Cancelling the picker changed the install path' }

    $phase = 'confirming folder selection'
    $open = [InstallerPickerDriver]::Invoke((Find-Control $window 'BrowseButton'))
    $dialog = Wait-Dialog $process.Id $window
    $dialogHandle = $dialog.Current.NativeWindowHandle
    $folderInput = Find-Control $dialog '1152'
    if (-not $folderInput) { throw 'Folder picker path field is missing' }
    [InstallerPickerDriver]::SetNativeText($folderInput.Current.NativeWindowHandle, $selected)
    [InstallerPickerDriver]::ClickNativeButton((Find-Control $dialog '1').Current.NativeWindowHandle)
    Wait-DialogClosed $dialogHandle
    Complete-Action $open
    $expected = Join-Path $selected 'AI Group'
    if ((Read-Path $window) -ne $expected) { throw "Folder selection was not applied: $(Read-Path $window)" }
    if (Test-Path -LiteralPath $expected) { throw 'Browsing unexpectedly created installation files' }
    $phase = 'checking error and retry controls'
    $field = Find-Control $window 'InstallPath'
    $before = $field.Current.BoundingRectangle
    # Trigger validation with an occupied temporary directory.
    $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($testRoot)
    Complete-Action ([InstallerPickerDriver]::Invoke((Find-Control $window 'PrimaryButton')))
    $deadline = [DateTime]::UtcNow.AddSeconds(8)
    do {
        Start-Sleep -Milliseconds 100
        $detail = Find-Control $window 'ErrorDetail'
        if ($detail -and -not $detail.Current.IsOffscreen) { break }
    } while ([DateTime]::UtcNow -lt $deadline)
    if (-not $detail -or $detail.Current.IsOffscreen) { throw 'Invalid target produced no visible recovery prompt' }
    if ($detail.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value.Length -lt 3) { throw 'Empty failure reason' }
    if ((Read-Path $window) -ne $testRoot) { throw 'Failed attempt lost the entered path' }
    if ($before -ne (Find-Control $window 'InstallPath').Current.BoundingRectangle) { throw 'Error moved the path field' }
    if ((Get-ChildItem -LiteralPath $testRoot).Count -ne 1) { throw 'Validation wrote to the refused folder' }
    Complete-Action ([InstallerPickerDriver]::Invoke((Find-Control $window 'DefaultButton')))
    $default = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Programs\AI Group'
    if ((Read-Path $window) -ne $default) { throw 'Default location did not reset' }
    if (-not (Find-Control $window 'PrimaryButton').Current.IsEnabled) { throw 'Retry is disabled after correcting the path' }
    Complete-Action ([InstallerPickerDriver]::Invoke((Find-Control $window 'SecondaryButton')))
    if (-not $process.WaitForExit(10000)) { throw 'Installer did not close' }
    Write-Output 'PASS: native picker, cancellation, automatic subfolder, stable visible error, preserved input and default path reset'
} catch {
    Write-Output "Picker test failed while $phase"
    Write-Output $_.ScriptStackTrace
    throw
} finally {
    if (-not $process.HasExited) {
        $process.CloseMainWindow() | Out-Null
        if (-not $process.WaitForExit(3000)) { $process.Kill() }
    }
    $process.Dispose()
}
