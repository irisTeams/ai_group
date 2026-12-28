param([string]$InstallerPath)
$ErrorActionPreference = 'Stop'
$desktopRoot = Split-Path $PSScriptRoot -Parent
$repoRoot = Split-Path (Split-Path $desktopRoot -Parent) -Parent
$version = (Get-Content (Join-Path $desktopRoot 'package.json') -Raw | ConvertFrom-Json).version
$installer = if ($InstallerPath) { [IO.Path]::GetFullPath($InstallerPath) } else { Join-Path $repoRoot "dist/windows/AI-Group-$version-Windows-x64-Setup.exe" }
$testRoot = Join-Path $desktopRoot ('.test-data/installer-paths-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $testRoot | Out-Null
$assembly = [Reflection.Assembly]::LoadFile($installer)
$installerType = $assembly.GetType('Installer')
$privateStatic = [Reflection.BindingFlags]'Static,NonPublic'
function Invoke-PathMethod([string]$Method, [string]$Value) {
    $methodInfo = $installerType.GetMethod($Method, $privateStatic)
    if (-not $methodInfo) { throw "Missing installer method: $Method" }
    try { return $methodInfo.Invoke($null, [object[]]@($Value)) }
    catch {
        $failure = $_.Exception
        while ($failure.InnerException) { $failure = $failure.InnerException }
        throw $failure
    }
}
function Assert-Path([string]$Method, [string]$InputPath, [string]$Expected) {
    $actual = Invoke-PathMethod $Method $InputPath
    if ($actual -cne $Expected) { throw "$Method returned '$actual', expected '$Expected'" }
}
function Assert-Rejected([string]$InputPath) {
    $rejected = $false
    try { Invoke-PathMethod 'SafeTarget' $InputPath | Out-Null }
    catch [InvalidOperationException] { $rejected = $true }
    if (-not $rejected) { throw "Unsafe or unrelated target was accepted: $InputPath" }
}

# Read-only regression probe: do not create anything at a drive root.
$driveRoot = [IO.Path]::GetPathRoot($testRoot)
$shortPath = 65..90 | ForEach-Object { Join-Path $driveRoot ([string][char]$_) } | Where-Object { -not (Test-Path -LiteralPath $_) } | Select-Object -First 1
if (-not $shortPath) { throw 'Could not find an unused short path for the read-only regression probe' }
Assert-Path 'SafeTarget' $shortPath $shortPath
Assert-Path 'SafeTarget' ($shortPath + '\') $shortPath
Assert-Path 'SafeTarget' ('  "' + $shortPath + '"  ') $shortPath
Assert-Path 'SafeTarget' ($shortPath.Replace('\', '/')) $shortPath
foreach ($driveCase in @($driveRoot.ToLowerInvariant(), $driveRoot.ToUpperInvariant())) {
    $path = $driveCase + $shortPath.Substring($driveRoot.Length)
    if ((Invoke-PathMethod 'SafeTarget' $path) -ine $shortPath) { throw "Drive case changed the destination: $path" }
}
$mounted = [Environment]::GetLogicalDrives()
$absent = 90..65 | ForEach-Object { ([string][char]$_) + ':\' } | Where-Object { $_ -notin $mounted } | Select-Object -First 1
if ($absent) { Assert-Rejected ($absent + 'AI Group') }

$unicodeName = ([string][char]0x5E94) + ([string][char]0x7528) + ' AI'
$custom = Join-Path $testRoot $unicodeName
Assert-Path 'SafeTarget' $custom $custom
New-Item -ItemType Directory -Path $custom | Out-Null
Assert-Path 'SafeTarget' $custom $custom
$oldTestRoot = $env:AI_GROUP_INSTALLER_TEST_ROOT
try {
    $env:AI_GROUP_INSTALLER_TEST_ROOT = $testRoot
    Assert-Path 'SafeTarget' '%AI_GROUP_INSTALLER_TEST_ROOT%\My App' (Join-Path $testRoot 'My App')
} finally { $env:AI_GROUP_INSTALLER_TEST_ROOT = $oldTestRoot }

foreach ($name in @('Programs (x64)', '100% Ready', '50% - 100%', 'AI Group v1.0', 'AUXiliary', 'COM10', 'LPT10.txt')) {
    $ordinary = Join-Path $testRoot $name
    New-Item -ItemType Directory -Path $ordinary | Out-Null
    Assert-Path 'NormalizeTarget' $ordinary $ordinary
    Assert-Path 'SafeTarget' $ordinary $ordinary
    Assert-Path 'SelectedInstallFolder' $ordinary (Join-Path $ordinary 'AI Group')
}
$missingVariable = '%AI_GROUP_UNDEFINED_' + [Guid]::NewGuid().ToString('N') + '%'
Assert-Rejected "$testRoot\$missingVariable\AI Group"

# Supply malformed paths verbatim to avoid normalization before validation.
foreach ($bad in @('invalid.', 'invalid..', 'invalid ', 'invalid?', 'inv*lid', 'bad:name', 'bad|name', 'bad"name')) {
    Assert-Rejected "$testRoot\$bad\AI Group"
}
Assert-Rejected "$testRoot\bad."
Assert-Rejected "$testRoot\bad "
Assert-Rejected ('"' + $testRoot + '\bad "')
Assert-Rejected "$testRoot\.\AI Group"
Assert-Rejected "$testRoot\nested\..\AI Group"
$devices = @('con', 'PRN', 'aUx.txt', 'Nul.ini', 'COM1', 'com9.bin', 'lPt1.dll', 'LPT9')
foreach ($digit in @(0x00B9, 0x00B2, 0x00B3)) {
    $devices += 'COM' + [char]$digit
    $devices += 'lpt' + [char]$digit + '.dat'
}
foreach ($device in $devices) {
    Assert-Rejected "$testRoot\$device"
    Assert-Rejected "$testRoot\$device\AI Group"
}

# Reject junction parents even for missing children. Some volumes lack junctions.
$linkTarget = Join-Path $testRoot 'empty-folder'
$junction = Join-Path $testRoot 'folder-link'
New-Item -ItemType Directory -Path $linkTarget | Out-Null
$created = $null
try { $created = New-Item -ItemType Junction -Path $junction -Value $linkTarget -ErrorAction Stop }
catch [IO.IOException], [UnauthorizedAccessException], [NotSupportedException] {
    Write-Output 'SKIP: junction creation unavailable on this volume'
}
if ($created) {
    try {
        Assert-Rejected $junction
        Assert-Rejected "$junction\AI Group"
    } finally {
        if (([IO.File]::GetAttributes($junction) -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            [IO.Directory]::Delete($junction, $false)
        }
    }
    Assert-Path 'SafeTarget' $linkTarget $linkTarget
}

$parent = Join-Path $testRoot 'Programs'
New-Item -ItemType Directory -Path $parent | Out-Null
[IO.File]::WriteAllText((Join-Path $parent 'keep.txt'), 'Do not alter unrelated files')
Assert-Path 'SelectedInstallFolder' $driveRoot (Join-Path $driveRoot 'AI Group')
Assert-Path 'SelectedInstallFolder' $parent (Join-Path $parent 'AI Group')
Assert-Path 'SafeTarget' (Invoke-PathMethod 'SelectedInstallFolder' $parent) (Join-Path $parent 'AI Group')
Assert-Path 'SelectedInstallFolder' (Join-Path $parent 'AI Group') (Join-Path $parent 'AI Group')
[IO.File]::WriteAllText((Join-Path $custom '.ai-group-install'), "com.aigroup.desktop`n")
Assert-Path 'SelectedInstallFolder' $custom $custom
Assert-Path 'SafeTarget' $custom $custom
Assert-Path 'BrowseStartFolder' (Join-Path $parent 'New\AI Group') $parent
Assert-Path 'BrowseStartFolder' $custom $custom

foreach ($value in @('', 'relative\app', 'C:app', '\app', '\\server\app', '\\?\C:\app', $driveRoot, ($driveRoot + '.'), ($driveRoot + 'app\..'))) {
    Assert-Rejected $value
}
foreach ($folder in @('Windows', 'UserProfile', 'DesktopDirectory', 'MyDocuments', 'LocalApplicationData', 'ApplicationData', 'ProgramFiles')) {
    $special = [Environment]::GetFolderPath([Environment+SpecialFolder]::$folder)
    if ($special) { Assert-Rejected $special }
}
Assert-Rejected (Join-Path ([Environment]::GetFolderPath('Windows')) 'AI Group')
Assert-Rejected $parent
Assert-Rejected (Join-Path $parent 'keep.txt')
Assert-Rejected "$parent\keep.txt\AI Group"
Assert-Rejected "$parent\keep.txt\nested\AI Group"
if ([IO.File]::ReadAllText((Join-Path $parent 'keep.txt')) -ne 'Do not alter unrelated files') { throw 'Path validation changed unrelated files' }
if (Test-Path -LiteralPath (Join-Path $parent 'AI Group')) { throw 'Folder selection created files before installation' }
if (Test-Path -LiteralPath $shortPath) { throw 'Read-only short-path probe changed the drive root' }
Write-Output 'PASS: local drives, Unicode, spaces, percent signs, folder selection, existing installs, invalid components, reserved devices and ancestor checks'
