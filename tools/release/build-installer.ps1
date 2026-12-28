$ErrorActionPreference = 'Stop'
function Get-Sha256([string]$Path) {
  $algorithm = [System.Security.Cryptography.SHA256]::Create()
  $stream = [System.IO.File]::OpenRead($Path)
  try { return ([System.BitConverter]::ToString($algorithm.ComputeHash($stream))).Replace('-', '').ToLowerInvariant() }
  finally { $stream.Dispose(); $algorithm.Dispose() }
}
$repoRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$desktopRoot = Join-Path $repoRoot 'apps/desktop'
$releaseRoot = Join-Path $repoRoot 'dist/windows'
$applicationRoot = Join-Path $releaseRoot 'win-unpacked'
$buildRoot = Join-Path $repoRoot 'build'
$compilerRoot = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319'
$compiler = Join-Path $compilerRoot 'csc.exe'
$version = (Get-Content (Join-Path $desktopRoot 'package.json') -Raw | ConvertFrom-Json).version
if (-not (Test-Path -LiteralPath (Join-Path $applicationRoot 'AI Group.exe'))) { throw 'Build the desktop app first: npm run build:app' }
New-Item -ItemType Directory -Force -Path $buildRoot | Out-Null
if ($version -notmatch '^\d+\.\d+\.\d+$') { throw 'Installer requires a numeric major.minor.patch version' }
$versionSource = Join-Path $buildRoot 'InstallerVersion.cs'
$appManifest = Join-Path $buildRoot 'Installer.manifest'
$sourceManifest = [System.IO.File]::ReadAllText((Join-Path $desktopRoot 'installer/app.manifest'))
[System.IO.File]::WriteAllText($appManifest, $sourceManifest.Replace('version="0.0.0.0"', ('version="' + $version + '.0"')))
[System.IO.File]::WriteAllText($versionSource, "[assembly: System.Reflection.AssemblyVersion(`"$version.0`")]`n[assembly: System.Reflection.AssemblyFileVersion(`"$version.0`")]`n")
$common = @('/nologo', '/target:winexe', '/platform:x64', '/optimize+', '/codepage:65001', '/nowarn:0162,0429',
  "/win32manifest:$appManifest",
  "/win32icon:$(Join-Path $desktopRoot 'assets/icon.ico')",
  "/resource:$(Join-Path $desktopRoot 'installer/Installer.xaml'),Installer.xaml",
  "/resource:$(Join-Path $repoRoot 'packages/workspace/public/brand/ai-group.png'),brand.png",
  '/reference:System.dll', '/reference:System.Core.dll', '/reference:System.Xaml.dll',
  '/reference:Microsoft.CSharp.dll', '/reference:System.IO.Compression.dll', '/reference:System.IO.Compression.FileSystem.dll',
  "/reference:$(Join-Path $compilerRoot 'WPF/PresentationFramework.dll')",
  "/reference:$(Join-Path $compilerRoot 'WPF/PresentationCore.dll')",
  "/reference:$(Join-Path $compilerRoot 'WPF/WindowsBase.dll')")
$sources = @('Installer.cs','InstallPaths.cs','InstallFiles.cs','InstallTransaction.cs','FolderPicker.cs') |
  ForEach-Object { Join-Path $desktopRoot ('installer/' + $_) }
$sources += $versionSource
& $compiler @common '/define:UNINSTALL' "/out:$(Join-Path $applicationRoot 'AIGroupUninstall.exe')" @sources
if ($LASTEXITCODE -ne 0) { throw 'Uninstaller compilation failed' }
$archive = Join-Path $buildRoot 'payload.zip'
$index = Join-Path $buildRoot 'payload.index'
$archiveHash = Join-Path $buildRoot 'payload.sha256'
if (Test-Path -LiteralPath $archive) { Remove-Item -LiteralPath $archive }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($applicationRoot, $archive, [System.IO.Compression.CompressionLevel]::Optimal, $false)
# Plan upgrades before extracting. The archive hash binds the payload, and
# per-file hashes let the installer skip unchanged files and verify staged bytes.
$entries = Get-ChildItem -LiteralPath $applicationRoot -File -Force -Recurse | Sort-Object FullName | ForEach-Object {
  $relative = $_.FullName.Substring($applicationRoot.Length + 1)
  (Get-Sha256 $_.FullName) + "`t" + $_.Length + "`t" + $relative
}
[System.IO.File]::WriteAllLines($index, [string[]]$entries, [System.Text.UTF8Encoding]::new($false))
$digest = Get-Sha256 $archive
[System.IO.File]::WriteAllText($archiveHash, $digest)
$setup = Join-Path $releaseRoot "AI-Group-$version-Windows-x64-Setup.exe"
& $compiler @common "/resource:$archive,payload.zip" "/resource:$archiveHash,payload.sha256" "/resource:$index,payload.index" "/out:$setup" @sources
if ($LASTEXITCODE -ne 0) { throw 'Installer compilation failed' }
$checksum = Get-Sha256 $setup
[System.IO.File]::WriteAllText((Join-Path $releaseRoot 'SHA256SUMS.txt'), "$checksum  $([System.IO.Path]::GetFileName($setup))`n")
Write-Output "Created $([System.IO.Path]::GetFileName($setup)) ($([Math]::Round((Get-Item -LiteralPath $setup).Length / 1MB, 1)) MB)"
