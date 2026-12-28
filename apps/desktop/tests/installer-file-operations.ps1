param([string]$InstallerPath)
$ErrorActionPreference = 'Stop'
$desktopRoot = Split-Path $PSScriptRoot -Parent
$repoRoot = Split-Path (Split-Path $desktopRoot -Parent) -Parent
$version = (Get-Content (Join-Path $desktopRoot 'package.json') -Raw | ConvertFrom-Json).version
$installer = if ($InstallerPath) { [IO.Path]::GetFullPath($InstallerPath) } else { Join-Path $repoRoot "dist/windows/AI-Group-$version-Windows-x64-Setup.exe" }
$testRoot = Join-Path $desktopRoot ('.test-data/file-operations-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $testRoot | Out-Null
# Exercise failed renames without filling a drive or killing setup.
Add-Type -TypeDefinition @'
using System;
using System.Collections;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
public static class InstallationProbe {
    static Type installer, changeType;
    static string target, work;
    static IList changes;
    static BindingFlags stat = BindingFlags.NonPublic | BindingFlags.Static;
    static BindingFlags field = BindingFlags.NonPublic | BindingFlags.Instance;
    static object Call(string name, params object[] args) {
        try { return installer.GetMethod(name, stat).Invoke(null, args); }
        catch (TargetInvocationException ex) { throw ex.InnerException; }
    }
    static string Hash(string text) {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(text))).Replace("-", "").ToLowerInvariant();
    }
    static string FileAt(string name) { return Path.Combine(target, name); }
    static void Put(string name, string text) { File.WriteAllText(FileAt(name), text); }
    static void Check(bool condition, string message) { if (!condition) throw new Exception(message); }
    static void Begin() {
        Check(!Directory.Exists(work), "Previous transaction leaked");
        Directory.CreateDirectory(work);
        File.WriteAllText(Path.Combine(work, "owner"), "com.aigroup.desktop.update/1");
        changes = (IList)Activator.CreateInstance(typeof(System.Collections.Generic.List<>).MakeGenericType(changeType));
    }
    static void Stage(string name, string after) {
        string before = File.Exists(FileAt(name)) ? Hash(File.ReadAllText(FileAt(name))) : "-";
        var record = Activator.CreateInstance(changeType, true);
        changeType.GetField("Relative", field).SetValue(record, name);
        changeType.GetField("Before", field).SetValue(record, before);
        changeType.GetField("After", field).SetValue(record, after == null ? "-" : Hash(after));
        changeType.GetField("Number", field).SetValue(record, changes.Count);
        if (after != null) File.WriteAllText(Path.Combine(work, changes.Count.ToString("D6") + ".new"), after);
        changes.Add(record);
    }
    static void Commit(int interruptAfter) {
        int n = 0;
        Call("ApplyPlan", target, work, changes, new Action<int>(v => {
            if (++n == interruptAfter) throw new OperationCanceledException();
        }));
    }
    static void Interrupt(int after) {
        try { Commit(after); throw new Exception("Expected simulated process interruption"); }
        catch (OperationCanceledException) { }
    }
    public static void Run(string exe, string root) {
        installer = Assembly.LoadFile(exe).GetType("Installer");
        changeType = installer.GetNestedType("Change", BindingFlags.NonPublic);
        target = root;
        work = FileAt(".ai-group-update");
        Call("CheckSpace", "F:\\", 0L, 0L, 0);
        try { Call("CheckSpace", "F:\\", 1024L, 1048576L, 3); throw new Exception("Accepted a full drive"); }
        catch (InvalidOperationException) { }
        Check((string)Call("CheckInstallPath", target, @"data\safe.txt") == FileAt(@"data\safe.txt"), "Invalid checked file path");
        try { Call("CheckInstallPath", target, new string('d', 260)); throw new Exception("Accepted too long file path"); }
        catch (InvalidOperationException) { }
        Directory.CreateDirectory(FileAt("occupied"));
        try { Call("CheckInstallPath", target, "occupied"); throw new Exception("Accepted a directory as a file"); }
        catch (InvalidOperationException) { }
        Directory.Delete(FileAt("occupied"), false);
        Begin();
        Stage(@"resources\utils\new.txt", "new");
        Stage("not-yet.txt", "not applied");
        Interrupt(1);
        Call("Recover", target);
        Check(Directory.GetFileSystemEntries(target).Length == 0, "Fresh install cannot be retried");
        Put("a.txt", "before");
        Put("b.txt", "locked");
        Begin();
        Stage("a.txt", "after!");
        Stage("b.txt", "second");
        using (var file = File.Open(FileAt("b.txt"), FileMode.Open, FileAccess.Read, FileShare.Read)) {
            try { Commit(0); throw new Exception("Replaced a locked file"); }
            catch (IOException) { }
            Call("Recover", target);
        }
        Check(File.ReadAllText(FileAt("a.txt")) == "before", "Earlier change not rolled back");
        Check(File.ReadAllText(FileAt("b.txt")) == "locked", "Locked file was damaged");
        Begin();
        Stage("a.txt", "after!");
        Stage("b.txt", "second");
        Stage("c.txt", "last");
        Interrupt(2);
        using (var file = File.Open(FileAt("b.txt"), FileMode.Open, FileAccess.Read, FileShare.None)) {
            try { Call("Recover", target); throw new Exception("Recovery should preserve a pending backup"); }
            catch (InvalidOperationException) { }
            Check(File.Exists(Path.Combine(work, "000001.old")), "Lost backup during rollback");
            Check(File.ReadAllText(FileAt("a.txt")) == "before", "One failure blocked the other repairs");
        }
        Call("Recover", target);
        Check(File.ReadAllText(FileAt("b.txt")) == "locked", "Second recovery failed");
        Check(!File.Exists(FileAt("c.txt")), "Unapplied file appeared");
        Begin();
        Stage("a.txt", "after!");
        Put("a.txt", "external edit");
        try { Commit(0); throw new Exception("An untracked edit was overwritten"); }
        catch (InvalidOperationException) { }
        Call("Recover", target);
        Check(File.ReadAllText(FileAt("a.txt")) == "external edit", "Recovery lost unrelated changes");
        string deep = new string('d', Math.Max(1, 234 - root.Length)) + ".txt";
        Put(deep, "old");
        Begin();
        Stage(deep, "new");
        Stage("a.txt", null);
        Commit(0);
        // Simulate a restart after the commit, before deleting backups.
        Call("Recover", target);
        Check(File.ReadAllText(FileAt(deep)) == "new", "Long filename replacement failed");
        Check(!File.Exists(FileAt("a.txt")), "A committed deletion was rolled back");
        Check(!Directory.Exists(work), "Committed backups were not cleaned up");
    }
}
'@
[InstallationProbe]::Run($installer, $testRoot)
Write-Output 'PASS: capacity, fresh retry, rollback with a locked file, interrupted recovery, external edits, committed deletion and long paths'
