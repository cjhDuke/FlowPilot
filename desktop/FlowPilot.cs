using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

static class Program
{
    internal static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    internal static readonly string Lib = Path.Combine(Root, "desktop", "lib");

    [DllImport("user32.dll")]
    internal static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")]
    internal static extern bool ShowWindowAsync(IntPtr window, int mode);
    [DllImport("user32.dll")]
    internal static extern bool IsIconic(IntPtr window);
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
        string instanceKey = @"Local\FlowPilot.CourseDesktop." + BitConverter.ToString(
            System.Security.Cryptography.SHA256.Create().ComputeHash(Encoding.UTF8.GetBytes(Root.TrimEnd('\\').ToLowerInvariant()))
        ).Replace("-", "").Substring(0, 12);
        bool first;
        using (var mutex = new Mutex(true, instanceKey, out first))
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
    bool shutdownStarted;
    bool allowClose;
    NotifyIcon tray;
    WebView2 webView;
    string pendingAgentId = "";
    readonly string controlToken = Guid.NewGuid().ToString("N") + Guid.NewGuid().ToString("N");
    Uri serverUri;

    internal Workspace()
    {
        Text = "FlowPilot · 本地工作台";
        try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(1170, 780);
        MinimumSize = new Size(640, 480);
        Controls.Add(status);
        tray = new NotifyIcon { Icon = this.Icon ?? SystemIcons.Application, Text = "FlowPilot", Visible = true };
        tray.BalloonTipClicked += OnNotificationActivated;
        tray.DoubleClick += OnNotificationActivated;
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
            info.EnvironmentVariables["FLOWPILOT_DESKTOP_CONTROL_TOKEN"] = controlToken;
            host = Process.Start(info);
            host.ErrorDataReceived += delegate(object obj, DataReceivedEventArgs evt) {
                if (evt.Data != null) lock (errors) errors.AppendLine(evt.Data);
            };
            host.BeginErrorReadLine();
            string address = null;
            Uri uri = null;
            while (!closing)
            {
                string line = await host.StandardOutput.ReadLineAsync();
                if (line == null) break;
                string candidate = line.Trim();
                if (!candidate.StartsWith("http://", StringComparison.OrdinalIgnoreCase) &&
                    !candidate.StartsWith("https://", StringComparison.OrdinalIgnoreCase)) continue;
                if (Uri.TryCreate(candidate, UriKind.Absolute, out uri) &&
                    (uri.Scheme == Uri.UriSchemeHttp || uri.Scheme == Uri.UriSchemeHttps))
                {
                    address = candidate;
                    break;
                }
            }
            if (closing) return;
            if (address == null)
            {
                host.WaitForExit();
                lock (errors) throw new InvalidOperationException("本地服务未能启动：\n" + errors);
            }
            serverUri = uri;

            ThreadPool.QueueUserWorkItem(async delegate {
                try
                {
                    while (!closing)
                    {
                        string line = await host.StandardOutput.ReadLineAsync();
                        if (line == null || closing) break;
                        if (line.StartsWith("FLOWPILOT_NOTIFY:"))
                        {
                            try
                            {
                                string payload = line.Substring("FLOWPILOT_NOTIFY:".Length);
                                string[] parts = payload.Split('\t');
                                string titleB64 = parts.Length > 0 ? parts[0] : "";
                                string bodyB64 = parts.Length > 1 ? parts[1] : "";
                                string level = parts.Length > 2 ? parts[2] : "info";
                                string agentIdB64 = parts.Length > 3 ? parts[3] : "";

                                string title = Encoding.UTF8.GetString(Convert.FromBase64String(titleB64));
                                string body = Encoding.UTF8.GetString(Convert.FromBase64String(bodyB64));
                                string agentId = agentIdB64.Length > 0 ? Encoding.UTF8.GetString(Convert.FromBase64String(agentIdB64)) : "";

                                BeginInvoke((MethodInvoker)delegate {
                                    if (closing || tray == null) return;
                                    pendingAgentId = agentId;
                                    ToolTipIcon tipIcon = ToolTipIcon.Info;
                                    if (level == "error") tipIcon = ToolTipIcon.Error;
                                    else if (level == "warning") tipIcon = ToolTipIcon.Warning;
                                    tray.ShowBalloonTip(8000, title, body, tipIcon);
                                });
                            }
                            catch (Exception) { }
                        }
                    }
                }
                catch (Exception) { }
            });

            CoreWebView2Environment.SetLoaderDllFolderPath(Program.Lib);
            var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "FlowPilot", "WebView2"));
            if (closing) return;
            webView = new WebView2 { Dock = DockStyle.Fill };
            Controls.Add(webView);
            await webView.EnsureCoreWebView2Async(env);
            if (closing) return;
            webView.CoreWebView2.DownloadStarting += SaveToDownloads;
            webView.BringToFront();
            webView.Source = uri;
        }
        catch (Exception error)
        {
            if (!closing) { status.Text = "工作台启动失败\n\n" + error.Message; status.BringToFront(); }
        }
    }

    internal void BringWindowToFront()
    {
        if (WindowState == FormWindowState.Minimized)
            WindowState = FormWindowState.Normal;
        if (Program.IsIconic(Handle))
            Program.ShowWindowAsync(Handle, 9);
        Show();
        TopMost = true;
        TopMost = false;
        Activate();
        BringToFront();
        Program.SetForegroundWindow(Handle);
    }

    void OnNotificationActivated(object sender, EventArgs args)
    {
        BringWindowToFront();
        if (!string.IsNullOrEmpty(pendingAgentId) && webView != null && webView.CoreWebView2 != null)
        {
            string escapedId = pendingAgentId.Replace("\\", "\\\\").Replace("'", "\\'");
            webView.CoreWebView2.ExecuteScriptAsync(string.Format("window.dispatchEvent(new CustomEvent('fp-open-main-agent', {{ detail: {{ agentId: '{0}' }} }}));", escapedId));
        }
    }

    internal static void SaveToDownloads(object sender, CoreWebView2DownloadStartingEventArgs download)
    {
        download.Handled = true;
    }

    int QueryActiveTaskCount()
    {
        if (serverUri == null) return 0;
        try
        {
            var request = (HttpWebRequest)WebRequest.Create(new Uri(serverUri, "/api/desktop/status"));
            request.Method = "GET";
            request.Proxy = null;
            request.Timeout = 1500;
            request.ReadWriteTimeout = 1500;
            request.Headers["X-FlowPilot-Control"] = controlToken;
            using (var response = (HttpWebResponse)request.GetResponse())
            using (var reader = new StreamReader(response.GetResponseStream(), Encoding.UTF8))
            {
                string body = reader.ReadToEnd();
                Match match = Regex.Match(body, "\"active_count\"\\s*:\\s*(\\d+)");
                int count;
                if (match.Success && int.TryParse(match.Groups[1].Value, out count)) return count;
            }
        }
        catch (Exception) { return -1; }
        return -1;
    }

    void RequestDesktopShutdown()
    {
        if (serverUri == null) return;
        try
        {
            var request = (HttpWebRequest)WebRequest.Create(new Uri(serverUri, "/api/desktop/shutdown"));
            request.Method = "POST";
            request.ContentLength = 0;
            request.Proxy = null;
            request.Timeout = 1500;
            request.ReadWriteTimeout = 1500;
            request.Headers["X-FlowPilot-Control"] = controlToken;
            using (var response = (HttpWebResponse)request.GetResponse()) { }
        }
        catch (Exception) { }
    }

    void KillProcessTree(int pid)
    {
        try
        {
            var info = new ProcessStartInfo("taskkill", "/F /T /PID " + pid) {
                UseShellExecute = false, CreateNoWindow = true, WindowStyle = ProcessWindowStyle.Hidden
            };
            using (var killer = Process.Start(info))
            {
                if (killer != null) killer.WaitForExit(5000);
            }
        }
        catch (Exception) { }
    }

    void ShutdownHostAndClose()
    {
        RequestDesktopShutdown();
        if (host != null)
        {
            try { if (!host.HasExited) host.StandardInput.Close(); } catch (Exception) { }
            try
            {
                if (!host.WaitForExit(8000))
                {
                    KillProcessTree(host.Id);
                    if (!host.WaitForExit(3000))
                    {
                        try { host.Kill(); } catch (Exception) { }
                        try { host.WaitForExit(2000); } catch (Exception) { }
                    }
                }
            }
            catch (Exception) { }
        }
        try
        {
            BeginInvoke((MethodInvoker)delegate
            {
                allowClose = true;
                Close();
            });
        }
        catch (Exception) { }
    }

    void ReleaseDesktopResources()
    {
        try
        {
            if (webView != null)
            {
                webView.Dispose();
                webView = null;
            }
        }
        catch (Exception) { }
        try
        {
            if (host != null && !host.HasExited) host.StandardInput.Close();
        }
        catch (Exception) { }
    }

    protected override void OnFormClosing(FormClosingEventArgs args)
    {
        if (allowClose)
        {
            ReleaseDesktopResources();
            base.OnFormClosing(args);
            return;
        }
        if (shutdownStarted)
        {
            args.Cancel = true;
            return;
        }
        bool needConfirm = args.CloseReason != CloseReason.WindowsShutDown;
        int active = (host != null && !host.HasExited) ? QueryActiveTaskCount() : 0;
        if (needConfirm && active != 0)
        {
            string message = active > 0
                ? "当前还有 " + active + " 个任务正在运行。\n\n"
                    + "关闭窗口会停止本地后端、调度器、worker 以及由其启动的 Codex 子进程，运行中的任务会被中断。\n\n"
                    + "确定要退出 FlowPilot 吗？"
                : "暂时无法确认后台是否仍有运行中的任务。\n\n"
                    + "关闭窗口会停止本地后端、调度器、worker 以及由其启动的 Codex 子进程，未完成的任务会被中断。\n\n"
                    + "确定要退出 FlowPilot 吗？";
            DialogResult answer = MessageBox.Show(
                this, message, "确认退出 FlowPilot",
                MessageBoxButtons.YesNo, MessageBoxIcon.Warning, MessageBoxDefaultButton.Button2);
            if (answer != DialogResult.Yes)
            {
                args.Cancel = true;
                return;
            }
        }
        args.Cancel = true;
        shutdownStarted = true;
        closing = true;
        if (tray != null) { tray.Visible = false; tray.Dispose(); tray = null; }
        Hide();
        var worker = new Thread(ShutdownHostAndClose);
        worker.IsBackground = true;
        worker.Start();
    }
}
