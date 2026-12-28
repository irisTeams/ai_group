$ErrorActionPreference = 'Stop'
$desktopRoot = Split-Path $PSScriptRoot -Parent
$repoRoot = Split-Path (Split-Path $desktopRoot -Parent) -Parent
$version = (Get-Content (Join-Path $desktopRoot 'package.json') -Raw | ConvertFrom-Json).version
$installer = Join-Path $repoRoot "dist/windows/AI-Group-$version-Windows-x64-Setup.exe"
if ((Get-Item -LiteralPath $installer).VersionInfo.FileVersion -ne "$version.0") { throw 'Installer version does not match the release' }
$testRoot = Join-Path $desktopRoot ('.test-data/installer-' + [Guid]::NewGuid().ToString('N'))
$unicode = [string][char]0x5E94 + [char]0x7528
$target = Join-Path $testRoot ($unicode + ' #1 & 100%\AI Group')
$profile = Join-Path $testRoot ($unicode + ' (x64) profile')
New-Item -ItemType Directory -Force -Path $testRoot | Out-Null
function Run-Setup([string]$Destination, [int]$ExpectedCode = 0) {
  $errorLog = Join-Path $testRoot ('setup-' + [Guid]::NewGuid().ToString('N') + '.stderr.log')
  $process = Start-Process -FilePath $installer -ArgumentList @('--silent', '--target', ('"' + $Destination + '"'), '--no-register', '--no-shortcuts') -WindowStyle Hidden -Wait -PassThru -RedirectStandardError $errorLog
  if ($process.ExitCode -ne $ExpectedCode) {
    $detail = Get-Content -LiteralPath $errorLog -Raw
    throw "Installer exit code $($process.ExitCode), expected $ExpectedCode. $detail"
  }
}
function Digest([string]$File) {
  $algorithm = [System.Security.Cryptography.SHA256]::Create()
  $stream = [System.IO.File]::OpenRead($File)
  try { return [System.BitConverter]::ToString($algorithm.ComputeHash($stream)) }
  finally { $stream.Dispose(); $algorithm.Dispose() }
}
$refusal = Join-Path $testRoot 'existing-files'
New-Item -ItemType Directory -Force -Path $refusal | Out-Null
[System.IO.File]::WriteAllText((Join-Path $refusal 'keep.txt'), 'Do not change this unrelated directory')
Run-Setup $refusal 1
if ((Get-ChildItem -LiteralPath $refusal).Count -ne 1) { throw 'Installer changed an unrelated directory' }
# Reject an overlong target before creating any entries.
$tooDeep = Join-Path $testRoot ('d' * [Math]::Max(1, 175 - $testRoot.Length))
Run-Setup $tooDeep 1
if (Test-Path -LiteralPath $tooDeep) { throw 'Path preflight left an incomplete installation' }
$originalTemp = $env:TEMP
$originalTmp = $env:TMP
$longTemp = Join-Path $testRoot ('long-system-temp-' + ('d' * 30))
New-Item -ItemType Directory -Path $longTemp | Out-Null
try {
  $env:TEMP = $longTemp
  $env:TMP = $longTemp
  Run-Setup $target
} finally { $env:TEMP = $originalTemp; $env:TMP = $originalTmp }
if ((Get-ChildItem -LiteralPath $longTemp -Filter 'AIGroup-setup-*').Count) { throw 'Staging files leaked into system TEMP' }
$application = Join-Path $target 'AI Group.exe'
$uninstaller = Join-Path $target 'AIGroupUninstall.exe'
if (-not (Test-Path -LiteralPath $application)) { throw 'Application executable missing after installation' }
$sentinel = Join-Path $target 'keep-user-note.txt'
[System.IO.File]::WriteAllText($sentinel, 'User file must survive upgrade and uninstall')
$manifest = Join-Path $target '.ai-group-install'
$managed = [System.IO.File]::ReadAllLines($manifest)
$index = Join-Path $target 'resources/frontend/index.html'
$oldIndex = [IO.File]::ReadAllBytes($index)
$beforeCollision = [IO.File]::ReadAllBytes($manifest)
try {
  # Preserve untracked files during upgrades.
  $reduced = @($managed | Where-Object { $_ -ne 'resources\frontend\index.html' })
  if ($reduced.Count -ne $managed.Length - 1) { throw 'Unexpected manifest format' }
  [IO.File]::WriteAllLines($manifest, [string[]]$reduced)
  [IO.File]::WriteAllText($index, 'user-provided file')
  Run-Setup $target 1
  if ([IO.File]::ReadAllText($index) -ne 'user-provided file') { throw 'Unknown collision was overwritten' }
} finally {
  [IO.File]::WriteAllBytes($index, $oldIndex)
  [IO.File]::WriteAllBytes($manifest, $beforeCollision)
}
# Unchanged dependencies need no replacement even if an open handle blocks deletion.
$unchanged = [IO.File]::Open($application, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
try { Run-Setup $target } finally { $unchanged.Dispose() }
# Lock the second replacement to force rollback after the executable changed.
$previousExecutable = [System.IO.File]::Open($application, [System.IO.FileMode]::Append)
try { $marker = [System.Text.Encoding]::UTF8.GetBytes('rollback-fixture'); $previousExecutable.Write($marker, 0, $marker.Length) }
finally { $previousExecutable.Dispose() }
$before = Digest $application
[IO.File]::WriteAllText($index, 'old index')
$locked = [System.IO.File]::Open($index, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read)
try { Run-Setup $target 1 } finally { $locked.Dispose() }
if ((Digest $application) -ne $before) { throw 'Failed upgrade damaged the old executable' }
if ([IO.File]::ReadAllText($index) -ne 'old index') { throw 'Locked file changed during rollback' }
if (Test-Path -LiteralPath (Join-Path $target '.ai-group-update')) { throw 'Rollback did not finish' }
Run-Setup $target
if ((Digest $application) -eq $before) { throw 'Retry did not replace the previous executable' }
if (-not (Test-Path -LiteralPath $sentinel)) { throw 'Upgrade removed unknown files' }
& node (Join-Path $PSScriptRoot 'electron-smoke.cjs') $application $profile
if ($LASTEXITCODE -ne 0) { throw 'Installed application smoke test failed' }
$removal = Start-Process -FilePath $uninstaller -ArgumentList @('--silent', '--no-register', '--no-shortcuts') -WindowStyle Hidden -PassThru -Wait
if ($removal.ExitCode -ne 0) { throw 'Uninstaller bootstrap failed' }
$deadline = [DateTime]::UtcNow.AddSeconds(60)
while ((Test-Path -LiteralPath (Join-Path $target '.ai-group-install')) -and [DateTime]::UtcNow -lt $deadline) { Start-Sleep -Milliseconds 200 }
if ((Test-Path -LiteralPath $application) -or (Test-Path -LiteralPath (Join-Path $target '.ai-group-install'))) { throw 'Uninstaller did not finish' }
if (-not (Test-Path -LiteralPath $sentinel)) { throw 'Uninstall removed user files' }
if (-not (Test-Path -LiteralPath (Join-Path $profile 'workspace/workspace.db'))) { throw 'Uninstall removed the workspace database' }
Write-Output 'PASS: Unicode and special characters, long TEMP, foreign files, path length, locked unchanged and changed files, rollback, upgrade, installed app, uninstall and user data'
