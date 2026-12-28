using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using Microsoft.Win32;

public static partial class Installer
{
    const string PathLengthHint = "安装路径过长，请选择靠近盘符的文件夹，例如 D:\\AI Group。";
    const string InvalidPathHint = "路径包含无效的文件夹名称，请检查后重试。";
    const string LinkHint = "安装路径包含目录链接，请选择普通文件夹。";
    static readonly StringComparer PathComparer = StringComparer.OrdinalIgnoreCase;
    static readonly Regex DeviceName = new Regex(@"^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])$",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    static string ExistingInstall()
    {
        try
        {
            using (var key = Registry.CurrentUser.OpenSubKey(UninstallKey))
            {
                var location = key == null ? null : key.GetValue("InstallLocation") as string;
                if (String.IsNullOrWhiteSpace(location)) return null;
                string candidate = NormalizeTarget(location);
                CheckLinks(candidate);
                return ValidInstall(candidate) || PendingUpdate(candidate) ? candidate : null;
            }
        }
        catch (Exception) { return null; } // A stale per-user entry must not block setup.
    }

    static void CheckComponent(string part)
    {
        // Validate before Win32 trims trailing dots or spaces and resolves device names.
        if (part.Length == 0 || part.EndsWith(".") || part.EndsWith(" ") ||
            part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 ||
            DeviceName.IsMatch(part.Split('.')[0].TrimEnd(' ')))
            throw new InvalidOperationException(InvalidPathHint);
    }

    static string NormalizeTarget(string value)
    {
        string path = (value ?? "").TrimStart();
        if (path.StartsWith("\""))
        {
            path = path.TrimEnd();
            if (path.Length < 2 || !path.EndsWith("\"")) throw new InvalidOperationException(InvalidPathHint);
            path = path.Substring(1, path.Length - 2);
        }
        path = Environment.ExpandEnvironmentVariables(path).Replace('/', '\\');
        if (Regex.IsMatch(path, @"%[A-Za-z_][\w().-]*%"))
            throw new InvalidOperationException("路径中有未定义的环境变量，请输入完整路径。");
        if (!Regex.IsMatch(path, @"^[a-zA-Z]:\\"))
            throw new InvalidOperationException("请选择本机文件夹，或输入完整路径，例如 D:\\AI Group。");
        foreach (string part in path.Substring(3).Split(new[] { '\\' }, StringSplitOptions.RemoveEmptyEntries))
            CheckComponent(part);
        try
        {
            string full = Path.GetFullPath(path);
            return full.Length > 3 ? full.TrimEnd('\\') : full;
        }
        catch (PathTooLongException) { throw new InvalidOperationException(PathLengthHint); }
        catch (ArgumentException) { throw new InvalidOperationException(InvalidPathHint); }
        catch (NotSupportedException) { throw new InvalidOperationException(InvalidPathHint); }
    }

    static string SafeTarget(string value)
    {
        string target = NormalizeTarget(value);
        string root = Path.GetPathRoot(target);
        if (PathComparer.Equals(target, root))
            throw new InvalidOperationException("请使用独立文件夹，例如 " + Path.Combine(root, "AI Group") + "。");
        var drive = new DriveInfo(root);
        if (drive.DriveType == DriveType.Network || drive.DriveType == DriveType.CDRom || !drive.IsReady)
            throw new InvalidOperationException("所选磁盘不可用，请选择已连接的本机磁盘。");
        string windows = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
        if (target.StartsWith(windows + "\\", StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("不能安装到 Windows 目录，请更换位置。");
        foreach (var folder in new[] {
            Environment.SpecialFolder.Windows, Environment.SpecialFolder.UserProfile, Environment.SpecialFolder.DesktopDirectory,
            Environment.SpecialFolder.MyDocuments, Environment.SpecialFolder.LocalApplicationData, Environment.SpecialFolder.ApplicationData,
            Environment.SpecialFolder.ProgramFiles, Environment.SpecialFolder.ProgramFilesX86, Environment.SpecialFolder.CommonApplicationData })
            if (PathComparer.Equals(target, Environment.GetFolderPath(folder).TrimEnd('\\')))
                throw new InvalidOperationException("请选择独立的 AI Group 文件夹。");
        CheckLinks(target);
        if (Directory.Exists(target) && Directory.EnumerateFileSystemEntries(target).Any() &&
            !ValidInstall(target) && !PendingUpdate(target))
            throw new InvalidOperationException("文件夹中已有其他文件，请选择空文件夹或原安装位置。");
        return target;
    }

    static FileAttributes? AttributesOf(string path)
    {
        try { return File.GetAttributes(path); }
        catch (FileNotFoundException) { return null; }
        catch (DirectoryNotFoundException) { return null; }
    }

    static void CheckLinks(string value)
    {
        for (var item = new DirectoryInfo(value); item != null; item = item.Parent)
        {
            var attrs = AttributesOf(item.FullName);
            if (!attrs.HasValue) continue;
            if ((attrs.Value & FileAttributes.ReparsePoint) != 0) throw new InvalidOperationException(LinkHint);
            if ((attrs.Value & FileAttributes.Directory) == 0)
                throw new InvalidOperationException("路径中已有同名文件，请更换文件夹。");
        }
    }

    static bool ValidInstall(string target)
    {
        string file = Inside(target, Manifest);
        return File.Exists(file) && File.ReadLines(file).FirstOrDefault() == Identity;
    }

    static string Inside(string root, string relative)
    {
        if (String.IsNullOrWhiteSpace(relative) || Path.IsPathRooted(relative) || relative.Contains('/') || relative.Contains(':'))
            throw new InvalidDataException("安装文件路径无效。");
        foreach (var part in relative.Split('\\')) CheckComponent(part);
        string full = Path.GetFullPath(Path.Combine(root, relative));
        if (!full.StartsWith(root.TrimEnd('\\') + "\\", StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("安装文件超出应用目录。");
        CheckLinks(Path.GetDirectoryName(full));
        var attrs = AttributesOf(full);
        if (attrs.HasValue && (attrs.Value & FileAttributes.ReparsePoint) != 0)
            throw new InvalidOperationException(LinkHint);
        return full;
    }

    static void EnsureClosed(string target)
    {
        foreach (string name in new[] { "AI Group", "ai-group-api" })
        foreach (var process in Process.GetProcessesByName(name))
        {
            bool active = false;
            try { active = process.MainModule.FileName.StartsWith(target + "\\", StringComparison.OrdinalIgnoreCase); }
            catch (System.ComponentModel.Win32Exception) { }
            catch (InvalidOperationException) { } // The process has just exited.
            finally { process.Dispose(); }
            if (active) throw new InvalidOperationException("请先退出 AI Group，再重试。");
        }
    }

    static string CheckInstallPath(string target, string relative)
    {
        if (target.Length + relative.Length + 1 >= 260)
            throw new InvalidOperationException(PathLengthHint);
        string destination = Inside(target, relative);
        if (Path.GetDirectoryName(destination).Length >= 248) throw new InvalidOperationException(PathLengthHint);
        if (Directory.Exists(destination))
            throw new InvalidOperationException("安装位置存在同名文件夹，请移走 " + relative + " 后重试。");
        return destination;
    }
}
