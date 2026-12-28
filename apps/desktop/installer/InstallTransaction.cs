using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;

public static partial class Installer
{
    // Short names on the install volume keep renames atomic and paths within MAX_PATH.
    const string UpdateFolder = ".ai-group-update";
    const string UpdateIdentity = Identity + ".update/1";
    const string Missing = "-";
    static readonly UTF8Encoding Utf8 = new UTF8Encoding(false);
    static readonly Regex DigestPattern = new Regex("^[0-9a-f]{64}$");
    static readonly Regex StageName = new Regex(@"^(?:owner|pending|done|plan\.tmp|\d{6}\.(?:new|old))$");

    sealed class Change
    {
        internal string Relative;
        internal string Before;
        internal string After;
        internal long Size;
        internal int Number;
        internal string Staged(string work) { return Inside(work, Number.ToString("D6") + ".new"); }
        internal string Backup(string work) { return Inside(work, Number.ToString("D6") + ".old"); }
    }

    static bool PendingUpdate(string target)
    {
        string work = Inside(target, UpdateFolder);
        if (!Directory.Exists(work)) return false;
        string owner = Inside(work, "owner");
        return File.Exists(owner) && File.ReadAllText(owner) == UpdateIdentity;
    }

    static void WriteDurable(string path, byte[] data)
    {
        using (var stream = new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
        {
            stream.Write(data, 0, data.Length);
            stream.Flush(true);
        }
    }

    static bool Cleanup(string target)
    {
        // Recovery deletes only known files, skipping links and unknown subtrees.
        try
        {
            string work = Inside(target, UpdateFolder);
            if (!Directory.Exists(work)) return true;
            if (Directory.EnumerateFileSystemEntries(work).Any())
            {
                if (!PendingUpdate(target) || File.Exists(Inside(work, "pending"))) return false;
                foreach (string path in Directory.GetFileSystemEntries(work))
                {
                    string name = Path.GetFileName(path);
                    if (!StageName.IsMatch(name)) return false;
                    if (name != "owner") File.Delete(Inside(work, name));
                }
                File.Delete(Inside(work, "owner"));
            }
            Directory.Delete(work);
            return true;
        }
        catch (Exception) { return false; }
    }

    static void RemoveEmptyFolders(string target, IEnumerable<string> relatives)
    {
        foreach (string relative in relatives.Distinct(PathComparer).OrderByDescending(path => path.Length))
        {
            try
            {
                string folder = Inside(target, relative);
                if (Directory.Exists(folder) && !Directory.EnumerateFileSystemEntries(folder).Any())
                    Directory.Delete(folder);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }

    static IEnumerable<string> ParentFolders(string relative)
    {
        string parent = Path.GetDirectoryName(relative);
        while (!String.IsNullOrEmpty(parent))
        {
            yield return parent;
            parent = Path.GetDirectoryName(parent);
        }
    }

    static void RecordPlan(string target, string work, List<Change> changes)
    {
        var lines = new List<string> { UpdateIdentity };
        foreach (string parent in changes.SelectMany(change => ParentFolders(change.Relative)).Distinct(PathComparer))
            if (!Directory.Exists(Inside(target, parent))) lines.Add("dir\t" + parent);
        foreach (var item in changes) lines.Add(item.Before + "\t" + item.After + "\t" + item.Relative);
        string temp = Inside(work, "plan.tmp");
        WriteDurable(temp, Utf8.GetBytes(String.Join("\n", lines) + "\n"));
        File.Move(temp, Inside(work, "pending"));
    }

    static void ApplyPlan(string target, string work, List<Change> changes, Action<int> progress)
    {
        RecordPlan(target, work, changes);
        foreach (Change item in changes)
        {
            string file = Inside(target, item.Relative);
            // Never overwrite a file created or edited while the payload was being staged.
            if (FileDigest(file) != item.Before)
                throw new InvalidOperationException("安装期间文件发生了变化，请退出应用后重试。");
            if (item.Before != Missing) File.Move(file, item.Backup(work));
            if (item.After != Missing)
            {
                Directory.CreateDirectory(Path.GetDirectoryName(file));
                File.Move(item.Staged(work), file);
            }
            progress(70 + (item.Number + 1) * 28 / changes.Count);
        }
        // This rename commits the transaction. Recovery rolls back only pending plans.
        File.Move(Inside(work, "pending"), Inside(work, "done"));
    }

    static void UndoFile(string target, string work, Change change)
    {
        string file = Inside(target, change.Relative);
        string backup = change.Backup(work);
        if (change.Before != Missing)
        {
            // No backup means this file was untouched or already restored.
            if (!File.Exists(backup)) return;
            if (FileDigest(backup) != change.Before) throw new InvalidDataException();
        }
        else if (File.Exists(change.Staged(work))) return;
        string current = FileDigest(file);
        if (current == change.Before) return;
        if (current != Missing)
        {
            if (current != change.After) throw new InvalidOperationException("文件已被修改，未覆盖。");
            File.Delete(file);
        }
        if (change.Before != Missing) File.Move(backup, file);
    }

    static void Rollback(string target, string work)
    {
        string pending = Inside(work, "pending");
        if (!File.Exists(pending)) return;
        var lines = File.ReadAllLines(pending);
        if (lines.Length == 0 || lines[0] != UpdateIdentity) throw new InvalidDataException();
        var changes = new List<Change>();
        var folders = new List<string>();
        var seen = new HashSet<string>(PathComparer);
        foreach (string line in lines.Skip(1))
        {
            var parts = line.Split('\t');
            if (parts.Length == 2 && parts[0] == "dir")
            {
                ValidateRelative(parts[1]);
                folders.Add(parts[1]);
                continue;
            }
            if (parts.Length != 3 || parts[0] == parts[1] || !seen.Add(parts[2]) ||
                (parts[0] != Missing && !DigestPattern.IsMatch(parts[0])) ||
                (parts[1] != Missing && !DigestPattern.IsMatch(parts[1]))) throw new InvalidDataException();
            ValidateRelative(parts[2]);
            changes.Add(new Change { Number = changes.Count, Before = parts[0], After = parts[1], Relative = parts[2] });
        }
        Exception failure = null;
        foreach (var item in changes.AsEnumerable().Reverse())
        {
            try { UndoFile(target, work, item); }
            catch (Exception error) { if (failure == null) failure = error; }
        }
        if (failure != null)
            throw new InvalidOperationException("部分文件还在使用，备份已保留。关闭占用的程序后，在同一位置重试。", failure);
        RemoveEmptyFolders(target, folders);
        File.Delete(pending);
    }

    static void Recover(string target)
    {
        string work = Inside(target, UpdateFolder);
        if (!Directory.Exists(work) && !File.Exists(work)) return;
        if (!PendingUpdate(target))
            throw new InvalidOperationException("安装位置已有同名临时目录，请更换位置。");
        Rollback(target, work);
        if (!Cleanup(target))
            throw new InvalidOperationException("上次安装的临时文件正在使用，请关闭相关程序后重试。");
    }
}
