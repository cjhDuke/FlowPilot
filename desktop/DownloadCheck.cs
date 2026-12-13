using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

static class DownloadCheck
{
    [STAThread]
    static int Main(string[] args)
    {
        int result = 1;
        EventHandler begin = null;
        begin = async delegate {
            Application.Idle -= begin;
            try { await Verify(args); result = 0; }
            catch (Exception error) { Console.Error.WriteLine(error); }
            finally { Application.ExitThread(); }
        };
        Application.Idle += begin;
        Application.Run();
        return result;
    }

    static async Task Verify(string[] args)
    {
        CoreWebView2Environment.SetLoaderDllFolderPath(args[2]);
        using (var form = new Form())
        using (var view = new WebView2())
        {
            form.Controls.Add(view);
            IntPtr parent = form.Handle;
            IntPtr child = view.Handle;
            var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(args[3], "profile-" + args[5]));
            await view.EnsureCoreWebView2Async(env);
            var core = view.CoreWebView2;
            core.Profile.DefaultDownloadFolderPath = args[4];
            var assembly = Assembly.LoadFrom(Path.Combine(args[1], "FlowPilot.exe"));
            var method = assembly.GetType("Workspace").GetMethod("SaveToDownloads", BindingFlags.Static | BindingFlags.NonPublic);
            var handler = (EventHandler<CoreWebView2DownloadStartingEventArgs>)Delegate.CreateDelegate(typeof(EventHandler<CoreWebView2DownloadStartingEventArgs>), method);
            core.DownloadStarting += handler;
            var done = new TaskCompletionSource<string>();
            core.DownloadStarting += delegate(object sender, CoreWebView2DownloadStartingEventArgs evt) {
                Console.WriteLine("Start: " + Path.GetFileName(evt.ResultFilePath));
                if (!evt.Handled) { evt.Cancel = true; done.TrySetException(new Exception("Download UI not suppressed")); return; }
                var op = evt.DownloadOperation;
                Action observe = delegate {
                    if (op.State == CoreWebView2DownloadState.Completed) done.TrySetResult(op.ResultFilePath);
                    if (op.State == CoreWebView2DownloadState.Interrupted) done.TrySetException(new IOException(op.InterruptReason.ToString()));
                };
                op.StateChanged += delegate { observe(); };
                observe();
            };
            core.Navigate(args[0]);
            var navigation = Stopwatch.StartNew();
            while (await core.ExecuteScriptAsync("(()=>{const b=Array.from(document.querySelectorAll('button.fp-row')).find(x=>x.textContent.includes('download check'));if(!b)return false;b.click();return true})()") != "true")
            {
                if (navigation.Elapsed.TotalSeconds > 20) throw new TimeoutException("Synthetic project did not appear on the landing page");
                await Task.Delay(100);
            }
            if (args[5] == "report")
            {
                while (await core.ExecuteScriptAsync("(()=>{const b=Array.from(document.querySelectorAll('button')).find(x=>x.textContent.trim()==='结果');if(!b)return false;b.click();return true})()") != "true")
                {
                    if (navigation.Elapsed.TotalSeconds > 25) throw new TimeoutException("Project results view did not render");
                    await Task.Delay(100);
                }
            }
            var timer = Stopwatch.StartNew();
            while (await core.ExecuteScriptAsync("!!document.querySelector('a[href*=\"/reports/\"]')") != "true")
            {
                if (timer.Elapsed.TotalSeconds > 20) throw new TimeoutException("Report link not rendered");
                await Task.Delay(80);
            }
            if (args[5] == "report")
            {
                await core.ExecuteScriptAsync("document.querySelector('a[href*=\"/reports/\"]').click()");
            }
            else
            {
                await core.ExecuteScriptAsync("document.querySelector('button[aria-label=\"更多操作\"]').click()");
                var menuTimer = Stopwatch.StartNew();
                while (await core.ExecuteScriptAsync("!!Array.from(document.querySelectorAll('[role=menuitem]')).find(x=>x.textContent.includes('导出 JSON'))") != "true")
                {
                    if (menuTimer.Elapsed.TotalSeconds > 5) throw new TimeoutException("Workflow export menu did not render");
                    await Task.Delay(100);
                }
                await core.ExecuteScriptAsync("Array.from(document.querySelectorAll('[role=menuitem]')).find(x=>x.textContent.includes('导出 JSON')).click()");
            }
            if (await Task.WhenAny(done.Task, Task.Delay(15000)) != done.Task) throw new TimeoutException("Download not completed");
            Console.WriteLine("Downloaded: " + Path.GetFileName(await done.Task));
            if (form.Visible) throw new InvalidOperationException("Test form became visible");
        }
    }
}
