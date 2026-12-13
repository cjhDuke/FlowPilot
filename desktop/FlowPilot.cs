using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

static class Program
{
    internal static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    internal static readonly string Lib = Path.Combine(Root, "desktop", "lib");

    [DllImport("user32.dll")]
    static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")]
    static extern bool ShowWindowAsync(IntPtr window, int mode);
    [DllImport("user32.dll")]
    static extern bool IsIconic(IntPtr window);
    [DllImport("user32.dll")]
    static extern bool SetProcessDpiAwarenessContext(IntPtr dpiFlag);
    [DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();

    static void EnableHighDpi()
    {
        try
        {
            if (!SetProcessDpiAwarenessContext(new IntPtr(-4)))
                SetProcessDPIAware();
        }
        catch
        {
            try { SetProcessDPIAware(); } catch { }
        }
    }

    [STAThread]
    static void Main()
    {
        EnableHighDpi();
        bool first;
        using (var mutex = new Mutex(true, @"Local\FlowPilot.CourseDesktop", out first))
        {
            if (!first)
            {
                var current = Process.GetCurrentProcess();
                foreach (var other in Process.GetProcessesByName(current.ProcessName))
                    using (other)
                        if (other.Id != current.Id && other.SessionId == current.SessionId && other.MainWindowHandle != IntPtr.Zero)
                        {
                            if (IsIconic(other.MainWindowHandle)) ShowWindowAsync(other.MainWindowHandle, 9);
                            SetForegroundWindow(other.MainWindowHandle);
                            break;
                        }
                return;
            }
            AppDomain.CurrentDomain.AssemblyResolve += delegate(object sender, ResolveEventArgs args)
            {
                string name = new AssemblyName(args.Name).Name;
                if (name != "Microsoft.Web.WebView2.Core" && name != "Microsoft.Web.WebView2.WinForms") return null;
                return Assembly.LoadFrom(Path.Combine(Lib, name + ".dll"));
            };
            try { Run(); }
            catch (Exception error) { MessageBox.Show(error.Message, "FlowPilot 启动失败"); }
        }
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static void Run()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new Workspace());
    }
}

sealed class Workspace : Form
{
    readonly Label status = new Label { Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter, Text = "正在启动本地工作台…" };
    readonly StringBuilder errors = new StringBuilder();
    Process host;
    bool closing;

    internal Workspace()
    {
        Text = "FlowPilot · 本地工作台";
        try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(1170, 780);
        MinimumSize = new Size(640, 480);
        Controls.Add(status);
        Shown += Open;
    }

    async void Open(object sender, EventArgs args)
    {
        try
        {
            string python = Path.Combine(Program.Root, ".venv", "Scripts", "python.exe");
            if (!File.Exists(python)) throw new FileNotFoundException("未找到项目 Python 环境，请按 README 安装。", python);
            var info = new ProcessStartInfo(python, "-X utf8 desktop/host.py") {
                WorkingDirectory = Program.Root, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardErrorEncoding = Encoding.UTF8, StandardOutputEncoding = Encoding.UTF8
            };
            host = Process.Start(info);
            host.ErrorDataReceived += delegate(object obj, DataReceivedEventArgs evt) {
                if (evt.Data != null) lock (errors) errors.AppendLine(evt.Data);
            };
            host.BeginErrorReadLine();
            string address = await host.StandardOutput.ReadLineAsync();
            if (closing) return;
            if (address == null)
            {
                host.WaitForExit();
                lock (errors) throw new InvalidOperationException("本地服务未能启动：\n" + errors);
            }
            CoreWebView2Environment.SetLoaderDllFolderPath(Program.Lib);
            var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "FlowPilot", "WebView2"));
            if (closing) return;
            var view = new WebView2 { Dock = DockStyle.Fill };
            Controls.Add(view);
            await view.EnsureCoreWebView2Async(env);
            if (closing) return;
            view.CoreWebView2.DownloadStarting += SaveToDownloads;
            view.BringToFront();
            view.Source = new Uri(address);
        }
        catch (Exception error)
        {
            if (!closing) { status.Text = "工作台启动失败\n\n" + error.Message; status.BringToFront(); }
        }
    }

    internal static void SaveToDownloads(object sender, CoreWebView2DownloadStartingEventArgs download)
    {
        download.Handled = true;
    }

    protected override void OnFormClosing(FormClosingEventArgs args)
    {
        closing = true;
        if (host != null) host.StandardInput.Close();
        base.OnFormClosing(args);
    }
}
