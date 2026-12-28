using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using Microsoft.Win32;

[assembly: AssemblyTitle("AI Group Setup")]
[assembly: AssemblyProduct("AI Group")]
[assembly: AssemblyCompany("AI Group contributors")]

public static partial class Installer
{
    const string Identity = "com.aigroup.desktop";
    const string Manifest = ".ai-group-install";
    const string UninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\AIGroup";
#if UNINSTALL
    const bool Removing = true;
#else
    const bool Removing = false;
#endif
    static string[] arguments;
    static Window window;
    static bool busy, complete;
    static string installationNote = "";
    static string destination;
    static readonly string DefaultTarget = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "AI Group");
    static T Control<T>(string name) where T : class { return window.FindName(name) as T; }
    static string Arg(string name) { int i = Array.IndexOf(arguments, name); return i >= 0 && i + 1 < arguments.Length ? arguments[i + 1] : null; }
    static bool Flag(string name) { return arguments.Contains(name); }
    static string Quote(string value) { return "\"" + value + "\""; }
    static Stream Resource(string name) { return Assembly.GetExecutingAssembly().GetManifestResourceStream(name); }

    [STAThread]
    public static int Main(string[] args)
    {
        arguments = args;
        try { return Run(); }
        catch (Exception error)
        {
            string message = Explain(error);
            if (Flag("--silent") || Arg("--preview") != null) Console.Error.WriteLine(message);
            else MessageBox.Show(message, Removing ? "卸载 AI Group" : "安装 AI Group", MessageBoxButton.OK, MessageBoxImage.Warning);
            return 1;
        }
    }

    static int Run()
    {
        int parentId;
        if (Int32.TryParse(Arg("--wait-parent"), out parentId))
        {
            try { using (var parent = Process.GetProcessById(parentId)) if (!parent.WaitForExit(15000)) throw new InvalidOperationException("上一个卸载程序还未退出，请稍后重试。"); }
            catch (ArgumentException) { }
        }
        destination = Arg("--target") ?? (Removing
            ? Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location)
            : ExistingInstall() ?? DefaultTarget);
        // Run the uninstaller from a private temporary directory so its own file can be removed.
        if (Removing && !Flag("--detached") && Arg("--preview") == null)
        {
            string folder = Path.Combine(Path.GetTempPath(), "AIGroup-uninstall-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(folder);
            string executable = Path.Combine(folder, "AIGroupUninstall.exe");
            File.Copy(Assembly.GetExecutingAssembly().Location, executable);
            Process.Start(new ProcessStartInfo(executable, "--detached --wait-parent " + Process.GetCurrentProcess().Id + " --target " + Quote(destination) +
                (Flag("--silent") ? " --silent" : "") + (Flag("--no-register") ? " --no-register" : "") +
                (Flag("--no-shortcuts") ? " --no-shortcuts" : "")) { UseShellExecute = false });
            return 0;
        }
        if (Flag("--silent"))
        {
            RunOperation(destination, false, delegate { });
            return 0;
        }
        var application = new Application();
        InitializeWindow();
        string preview = Arg("--preview");
        if (preview != null)
        {
            if (Arg("--screen") == "progress") { SetBusy(true); ShowProgress(46); }
            if (Arg("--screen") == "complete") ShowComplete();
            if (Arg("--screen") == "error") ShowError(new UnauthorizedAccessException());
            var content = (FrameworkElement)window.Content;
            content.Measure(new Size(window.Width, window.Height));
            content.Arrange(new Rect(0, 0, window.Width, window.Height)); content.UpdateLayout();
            var bitmap = new RenderTargetBitmap((int)window.Width, (int)window.Height, 96, 96, PixelFormats.Pbgra32); bitmap.Render(content);
            var encoder = new PngBitmapEncoder(); encoder.Frames.Add(BitmapFrame.Create(bitmap));
            using (var stream = File.Create(preview)) encoder.Save(stream);
            return 0;
        }
        application.Run(window);
        return 0;
    }

    static void InitializeWindow()
    {
        using (var stream = Resource("Installer.xaml")) window = (Window)XamlReader.Load(stream);
        window.MaxHeight = SystemParameters.WorkArea.Height;
        window.MaxWidth = SystemParameters.WorkArea.Width;
        using (var stream = Resource("brand.png"))
        {
            var image = new BitmapImage(); image.BeginInit(); image.CacheOption = BitmapCacheOption.OnLoad; image.StreamSource = stream; image.EndInit(); image.Freeze();
            Control<Image>("BrandImage").Source = image;
        }
        var input = Control<TextBox>("InstallPath");
        input.Text = destination;
        input.ToolTip = destination;
        input.TextChanged += (s, e) =>
        {
            input.ToolTip = input.Text;
            if (!busy && !Removing && !complete)
            {
                Control<Button>("PrimaryButton").IsEnabled = !String.IsNullOrWhiteSpace(input.Text);
                Control<Button>("PrimaryButton").Content = "安装";
                Control<Border>("ErrorPanel").Visibility = Visibility.Collapsed;
                Control<TextBlock>("Heading").Text = "安装 AI Group";
            }
        };
        Control<TextBlock>("FooterLabel").Text = Assembly.GetExecutingAssembly().GetName().Version.ToString(3) + " · Windows x64";
        Control<Grid>("DragArea").MouseLeftButtonDown += (s, e) => { if (e.OriginalSource is Grid || e.OriginalSource is TextBlock) window.DragMove(); };
        Control<Button>("CloseButton").Click += (s, e) => window.Close();
        Control<Button>("SecondaryButton").Click += (s, e) => window.Close();
        window.Closing += (s, e) => { if (busy) e.Cancel = true; };
        window.KeyDown += (s, e) => { if (e.Key == Key.Escape && !busy) window.Close(); };
        Control<Button>("DefaultButton").Click += (s, e) =>
        {
            input.Text = DefaultTarget;
            input.Focus();
            input.CaretIndex = input.Text.Length;
        };
        Control<Button>("BrowseButton").Click += (s, e) => BrowseInstallPath();
        Control<Button>("PrimaryButton").Click += async (s, e) => await Execute();
        if (Removing)
        {
            window.Title = "卸载 AI Group";
            Control<TextBlock>("WindowLabel").Text = "AI Group 卸载程序";
            Control<TextBlock>("Heading").Text = "卸载 AI Group";
            Control<TextBlock>("Description").Text = destination;
            Control<StackPanel>("OptionsPanel").Visibility = Visibility.Collapsed;
            Control<Border>("RetentionPanel").Visibility = Visibility.Visible;
            Control<Button>("PrimaryButton").Content = "卸载";
        }
    }

    static void BrowseInstallPath()
    {
        try
        {
            var input = Control<TextBox>("InstallPath");
            string selected = FolderPicker.Select(window, BrowseStartFolder(input.Text));
            if (selected == null) return;
            input.Text = SelectedInstallFolder(selected);
            input.Focus();
            input.CaretIndex = input.Text.Length;
            input.BringIntoView();
        }
        catch (Exception error) { ShowError(error); }
    }

    static string BrowseStartFolder(string value)
    {
        string candidate;
        try { candidate = NormalizeTarget(value); }
        catch (InvalidOperationException) { candidate = DefaultTarget; }
        while (!Directory.Exists(candidate))
        {
            var parent = Directory.GetParent(candidate);
            if (parent == null) return Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            candidate = parent.FullName;
        }
        return candidate;
    }

    static string SelectedInstallFolder(string value)
    {
        string selected = NormalizeTarget(value);
        // Preserve an existing installation, including one with a custom folder name.
        if (ValidInstall(selected) || PendingUpdate(selected) || String.Equals(Path.GetFileName(selected), "AI Group", StringComparison.OrdinalIgnoreCase)) return selected;
        return Path.Combine(selected, "AI Group");
    }

    static void HideDetails()
    {
        foreach (string name in new[] { "OptionsPanel", "RetentionPanel", "ProgressPanel", "FinishedPanel", "ErrorPanel" })
            Control<FrameworkElement>(name).Visibility = Visibility.Collapsed;
        Control<ScrollViewer>("DetailsScroll").ScrollToTop();
    }

    static void SetBusy(bool value)
    {
        busy = value;
        Control<StackPanel>("OptionsPanel").IsEnabled = !value;
        Control<Button>("PrimaryButton").IsEnabled = !value &&
            (complete || Removing || !String.IsNullOrWhiteSpace(Control<TextBox>("InstallPath").Text));
        Control<Button>("SecondaryButton").IsEnabled = !value;
        Control<Button>("CloseButton").IsEnabled = !value;
    }

    static async Task Execute()
    {
        if (busy) return;
        if (complete)
        {
            try
            {
                if (!Removing) Process.Start(new ProcessStartInfo(Path.Combine(destination, "AI Group.exe")) { WorkingDirectory = destination, UseShellExecute = true });
                window.Close();
            }
            catch (Exception)
            {
                Control<TextBlock>("Heading").Text = "应用启动失败";
                Control<TextBlock>("FinishedTitle").Text = "请检查安装目录中的 AI Group.exe";
                Control<TextBlock>("FinishedDetail").Text = destination;
                Control<Button>("PrimaryButton").Content = "重新打开";
                Control<Button>("SecondaryButton").Content = "关闭";
                Control<Button>("SecondaryButton").Visibility = Visibility.Visible;
            }
            return;
        }
        if (!Removing) destination = Control<TextBox>("InstallPath").Text;
        bool shortcut = Control<CheckBox>("DesktopShortcut").IsChecked == true;
        SetBusy(true);
        int latest = 0;
        var progress = new Progress<int>(value =>
        {
            latest = value;
            if (busy && Control<StackPanel>("ProgressPanel").IsVisible) Progress(value);
        });
        try
        {
            var work = Task.Run(() => RunOperation(destination, shortcut, value => ((IProgress<int>)progress).Report(value)));
            // Validate before showing progress to avoid a layout jump on error.
            await Task.WhenAny(work, Task.Delay(180));
            if (!work.IsCompleted) ShowProgress(latest);
            destination = await work;
            complete = true; ShowComplete();
        }
        catch (Exception e)
        {
            ShowError(e);
        }
        finally { SetBusy(false); }
    }

    static void ShowProgress(int value)
    {
        HideDetails();
        Control<TextBlock>("Heading").Text = Removing ? "正在卸载" : "正在安装 AI Group";
        Control<TextBlock>("Description").Text = destination;
        Control<StackPanel>("ProgressPanel").Visibility = Visibility.Visible;
        Control<Button>("PrimaryButton").Content = Removing ? "正在卸载…" : "正在安装…";
        Progress(value);
    }
    static void Progress(int value)
    {
        Control<ProgressBar>("InstallProgress").Value = value;
        Control<TextBlock>("ProgressValue").Text = value + "%";
        Control<TextBlock>("ProgressLabel").Text = value < 5 ? "正在检查安装位置" : Removing ? "正在移除应用文件"
            : value < 70 ? "正在校验与解压文件" : value < 98 ? "正在更新应用文件" : "即将完成";
    }
    static void ShowComplete()
    {
        HideDetails();
        Control<TextBlock>("Heading").Text = Removing ? "卸载完成" : "安装完成";
        Control<TextBlock>("Description").Text = "";
        Control<StackPanel>("FinishedPanel").Visibility = Visibility.Visible;
        Control<TextBlock>("FinishedTitle").Text = Removing ? "会话、文档和设置已保留" : "安装位置";
        Control<TextBlock>("FinishedDetail").Text = Removing
            ? (installationNote.Length > 0 ? installationNote : "重新安装后可继续使用。")
            : destination + (installationNote.Length > 0 ? "\n" + installationNote : "");
        Control<Button>("PrimaryButton").Content = Removing ? "完成" : "打开 AI Group";
        Control<Button>("SecondaryButton").Visibility = Visibility.Collapsed;
    }

    static string Explain(Exception error)
    {
        if (error is InvalidOperationException) return error.Message;
        if (error is PathTooLongException) return PathLengthHint;
        if (error is InvalidDataException) return BrokenSetup;
        if (error is UnauthorizedAccessException || error is System.Security.SecurityException)
            return Removing ? "无法修改安装目录，请检查文件权限。" : "无法写入此位置，请使用默认位置或其他可写文件夹。";
        switch (error.HResult & 65535)
        {
            case 32: case 33: return "文件正被占用，请退出 AI Group 并关闭相关程序后重试。";
            case 39: case 112: return "所选磁盘空间不足，请释放空间后重试。";
            case 3: case 15: case 21: return "找不到所选位置，请检查磁盘连接和路径。";
            case 19: return "所选磁盘为只读，请更换安装位置。";
        }
        return "文件操作未完成，请检查路径和权限后重试（" + error.HResult.ToString("X8") + "）。";
    }

    static void ShowError(Exception error)
    {
        HideDetails();
        Control<TextBlock>("Heading").Text = Removing ? "卸载失败" : "安装失败";
        Control<TextBlock>("Description").Text = "";
        Control<Border>("ErrorPanel").Visibility = Visibility.Visible;
        Control<TextBox>("ErrorDetail").Text = Explain(error);
        Control<FrameworkElement>(Removing ? "RetentionPanel" : "OptionsPanel").Visibility = Visibility.Visible;
        Control<Button>("PrimaryButton").Content = "重试";
    }

    static void Register(string target)
    {
        using (var key = Registry.CurrentUser.CreateSubKey(UninstallKey))
        {
            key.SetValue("DisplayName", "AI Group"); key.SetValue("DisplayVersion", Assembly.GetExecutingAssembly().GetName().Version.ToString(3)); key.SetValue("Publisher", "AI Group contributors");
            key.SetValue("InstallLocation", target); key.SetValue("DisplayIcon", Path.Combine(target, "AI Group.exe"));
            key.SetValue("UninstallString", Quote(Path.Combine(target, "AIGroupUninstall.exe")));
            key.SetValue("QuietUninstallString", Quote(Path.Combine(target, "AIGroupUninstall.exe")) + " --silent");
            key.SetValue("NoModify", 1); key.SetValue("NoRepair", 1);
        }
    }
    static void Shortcut(string folder, string target, bool remove)
    {
        string file = Path.Combine(folder, "AI Group.lnk");
        if (remove && !File.Exists(file)) return;
        string executable = Path.Combine(target, "AI Group.exe");
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic shortcut = null;
        try
        {
            shortcut = shell.CreateShortcut(file);
            if (remove)
            {
                if (PathComparer.Equals((string)shortcut.TargetPath, executable)) File.Delete(file);
                return;
            }
            shortcut.TargetPath = executable;
            shortcut.WorkingDirectory = target;
            shortcut.IconLocation = executable + ",0";
            shortcut.Description = "AI Group";
            shortcut.Save();
        }
        finally
        {
            if (shortcut != null) System.Runtime.InteropServices.Marshal.FinalReleaseComObject(shortcut);
            System.Runtime.InteropServices.Marshal.FinalReleaseComObject(shell);
        }
    }
}
