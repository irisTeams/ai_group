using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Security.Cryptography;
using System.Threading;
using Microsoft.Win32;

public static partial class Installer
{
    const string BrokenSetup = "安装包不完整，请重新下载安装包。";

    static string Digest(Stream stream)
    {
        using (var hash = SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }

    static string FileDigest(string file)
    {
        if (!File.Exists(file)) return Missing;
        using (var input = File.OpenRead(file)) return Digest(input);
    }

    static void ValidateRelative(string relative)
    {
        if (String.IsNullOrWhiteSpace(relative) || relative.Contains('/') || relative.Contains(':') ||
            PathComparer.Equals(relative.Split('\\')[0], UpdateFolder))
            throw new InvalidDataException(BrokenSetup);
        foreach (string part in relative.Split('\\')) CheckComponent(part);
    }

    static string[] PreviousFiles(string target)
    {
        if (!ValidInstall(target)) return new string[0];
        var files = File.ReadAllLines(Inside(target, Manifest)).Skip(1).ToArray();
        var known = new HashSet<string>(PathComparer) { Manifest };
        foreach (string relative in files)
        {
            ValidateRelative(relative);
            if (!known.Add(relative)) throw new InvalidOperationException("原安装清单不完整，请选择新的空文件夹。");
        }
        return files;
    }

    static List<Change> PackageFiles(out byte[] manifest)
    {
        var files = new List<Change>();
        var known = new HashSet<string>(PathComparer) { Manifest };
        using (var index = new StreamReader(Resource("payload.index")))
        {
            while (!index.EndOfStream)
            {
                var parts = index.ReadLine().Split('\t');
                long length;
                if (parts.Length != 3 || !DigestPattern.IsMatch(parts[0]) || !Int64.TryParse(parts[1], out length) ||
                    length < 0 || !known.Add(parts[2])) throw new InvalidDataException(BrokenSetup);
                ValidateRelative(parts[2]);
                files.Add(new Change { Relative = parts[2], After = parts[0], Size = length });
            }
        }
        if (!known.Contains("AI Group.exe") || !known.Contains("AIGroupUninstall.exe") ||
            !known.Contains(@"resources\frontend\index.html") || !known.Contains(@"resources\backend\ai-group-api.exe"))
            throw new InvalidDataException(BrokenSetup);
        manifest = Utf8.GetBytes(String.Join("\r\n", new[] { Identity }.Concat(files.Select(item => item.Relative))) + "\r\n");
        return files;
    }

    static List<Change> PlanChanges(string target, string[] previous, List<Change> files, byte[] manifest)
    {
        var known = new HashSet<string>(previous, PathComparer);
        var entries = new List<Change>(files);
        var removed = previous.Except(files.Select(item => item.Relative), PathComparer);
        entries.AddRange(removed.Select(relative => new Change { Relative = relative, After = Missing }));
        var marker = new Change { Relative = Manifest, After = Missing };
        if (manifest != null)
        {
            using (var stream = new MemoryStream(manifest)) marker.After = Digest(stream);
            marker.Size = manifest.LongLength;
        }
        // The manifest is installed (or removed) only after the application.
        entries.Add(marker);
        var changes = new List<Change>();
        foreach (var item in entries)
        {
            string path = CheckInstallPath(target, item.Relative);
            if (File.Exists(path) && item.Relative != Manifest && !known.Contains(item.Relative))
                throw new InvalidOperationException("已有同名文件，请移走 " + item.Relative + " 或更换安装位置。");
            item.Before = FileDigest(path);
            if (item.Before == item.After) continue;
            if (item.Before != Missing && (File.GetAttributes(path) & FileAttributes.ReadOnly) != 0)
                throw new InvalidOperationException("请取消 " + item.Relative + " 的只读属性后重试。");
            item.Number = changes.Count;
            changes.Add(item);
        }
        return changes;
    }

    static void CheckSpace(string root, long availableBytes, long pendingBytes, int count)
    {
        // Renaming existing files needs space only for allocation and journal overhead.
        if (count == 0) return;
        long needed = pendingBytes + (count + 16L) * 4096;
        if (availableBytes < needed)
            throw new InvalidOperationException(root.Substring(0, 2) + " 空间不足，至少还需释放 " +
                Math.Ceiling((needed - availableBytes) / 1048576.0) + " MB。");
    }

    static void ExtractChanges(string work, List<Change> changes, byte[] manifest, Action<int> progress)
    {
        using (var stream = Resource("payload.zip"))
        {
            if (stream == null) throw new InvalidDataException(BrokenSetup);
            using (var reader = new StreamReader(Resource("payload.sha256")))
                if (Digest(stream) != reader.ReadToEnd().Trim()) throw new InvalidDataException(BrokenSetup);
            stream.Position = 0;
            using (var archive = new ZipArchive(stream, ZipArchiveMode.Read))
            {
                var entries = archive.Entries.Where(entry => !String.IsNullOrEmpty(entry.Name))
                    .ToDictionary(entry => entry.FullName.Replace('/', '\\'), PathComparer);
                long total = Math.Max(1, changes.Sum(change => change.Size)), done = 0;
                var buffer = new byte[131072];
                int last = 5;
                foreach (var item in changes)
                {
                    if (item.After == Missing) continue;
                    string staged = item.Staged(work);
                    if (item.Relative == Manifest) WriteDurable(staged, manifest);
                    else
                    {
                        ZipArchiveEntry entry;
                        if (!entries.TryGetValue(item.Relative, out entry) || entry.Length != item.Size)
                            throw new InvalidDataException(BrokenSetup);
                        using (var input = entry.Open())
                        using (var output = new FileStream(staged, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                        {
                            int n;
                            while ((n = input.Read(buffer, 0, buffer.Length)) > 0)
                            {
                                output.Write(buffer, 0, n);
                                done += n;
                                int value = 5 + (int)(done * 64 / total);
                                if (value > last) { last = value; progress(value); }
                            }
                            output.Flush(true);
                        }
                    }
                    if (FileDigest(staged) != item.After) throw new InvalidDataException(BrokenSetup);
                }
            }
        }
    }

    static void UpdateFiles(string target, bool remove, Action<int> progress)
    {
        EnsureClosed(target);
        Recover(target);
        if (remove && !ValidInstall(target))
            throw new InvalidOperationException("找不到已安装的 AI Group，未移除任何文件。");
        string[] previous = PreviousFiles(target);
        byte[] manifest = null;
        var files = remove ? new List<Change>() : PackageFiles(out manifest);
        progress(2);
        var changes = PlanChanges(target, previous, files, manifest);
        if (changes.Count == 0) return;
        var drive = new DriveInfo(Path.GetPathRoot(target));
        CheckSpace(drive.Name, drive.AvailableFreeSpace, changes.Sum(change => change.Size), changes.Count);
        progress(5);
        bool fresh = !Directory.Exists(target);
        string work = Inside(target, UpdateFolder);
        Directory.CreateDirectory(work);
        try
        {
            WriteDurable(Inside(work, "owner"), Utf8.GetBytes(UpdateIdentity));
            if (!remove) ExtractChanges(work, changes, manifest, progress);
            EnsureClosed(target);
            ApplyPlan(target, work, changes, progress);
        }
        catch
        {
            Rollback(target, work);
            Cleanup(target);
            if (fresh) TryRemoveEmpty(target);
            throw;
        }
        if (!Cleanup(target)) installationNote = "临时文件正在使用，下次安装会继续清理。";
        RemoveEmptyFolders(target, previous.Except(files.Select(item => item.Relative), PathComparer).SelectMany(ParentFolders));
        if (remove) TryRemoveEmpty(target);
    }

    static void TryRemoveEmpty(string target)
    {
        try { if (Directory.Exists(target) && !Directory.EnumerateFileSystemEntries(target).Any()) Directory.Delete(target); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    static string RunOperation(string requested, bool shortcut, Action<int> progress)
    {
        using (var gate = new Mutex(false, @"Local\AIGroup.Desktop.Setup"))
        {
            bool locked;
            try { locked = gate.WaitOne(0); }
            catch (AbandonedMutexException) { locked = true; }
            if (!locked) throw new InvalidOperationException("另一个安装或卸载任务正在进行，请稍后重试。");
            try
            {
                // Validate once under the installer lock. All subsequent steps use the same path.
                string target = SafeTarget(requested);
                installationNote = "";
                bool registered = Removing && !Flag("--no-register") && PathComparer.Equals(ExistingInstall(), target);
                UpdateFiles(target, Removing, progress);
                // Registration and shortcuts can fail independently after commit.
                try
                {
                    if (registered) Registry.CurrentUser.DeleteSubKeyTree(UninstallKey, false);
                    if (!Removing && !Flag("--no-register")) Register(target);
                }
                catch (Exception) { installationNote = Removing ? "请在系统设置中移除旧的应用条目。" : "未能注册卸载入口，可在安装目录运行 AIGroupUninstall.exe。"; }
                if (!Flag("--no-shortcuts"))
                {
                    TryShortcut(Environment.SpecialFolder.Programs, target);
                    if (Removing || shortcut) TryShortcut(Environment.SpecialFolder.DesktopDirectory, target);
                }
                progress(100);
                return target;
            }
            finally { gate.ReleaseMutex(); }
        }
    }

    static void TryShortcut(Environment.SpecialFolder folder, string target)
    {
        try
        {
            string directory = Environment.GetFolderPath(folder);
            if (String.IsNullOrEmpty(directory)) throw new DirectoryNotFoundException();
            Shortcut(directory, target, Removing);
        }
        catch (Exception)
        {
            if (installationNote.Length == 0)
                installationNote = Removing ? "快捷方式未能移除。" : "快捷方式未能创建，请从安装目录打开 AI Group.exe。";
        }
    }
}
