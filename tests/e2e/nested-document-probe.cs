// SPDX-License-Identifier: GPL-3.0-or-later
// Checks that an HTML document shown in a modal dialog loads and runs its
// script while the script of another document waits for that dialog. Power BI
// Desktop does this when Options shows "Feature requires a restart" from the
// handler of its OK button. The outer page calls the host from a timer; the
// host shows a modal form with a second browser, whose page must
// call back before the form times out.
using System;
using System.Runtime.InteropServices;
using System.Windows.Forms;

[ComVisible(true), ClassInterface(ClassInterfaceType.AutoDispatch)]
public class NestedDocumentHost
{
    public string Result = "not called";
    public bool InnerReady;
    Form owner;

    public NestedDocumentHost(Form owner) { this.owner = owner; }

    // Called by the outer page's load handler; returns only when the dialog closes.
    public void OpenNested()
    {
        using (var dialog = new Form { Text = "pbi-linux nested document test", Width = 360, Height = 160 })
        using (var browser = new WebBrowser { Dock = DockStyle.Fill, ScriptErrorsSuppressed = true })
        using (var timer = new Timer { Interval = 10000 })
        {
            browser.ObjectForScripting = this;
            dialog.Controls.Add(browser);
            timer.Tick += delegate { timer.Stop(); dialog.Close(); };
            dialog.Shown += delegate {
                timer.Start();
                browser.DocumentText = "<html><body>inner<script>" +
                    "setTimeout(function(){window.external.Ready();},0);" +
                    "</script></body></html>";
            };
            dialog.ShowDialog(owner);
        }
        Result = InnerReady ? "inner document ran its script" : "inner document did not run its script within 10 s";
    }

    public void Ready()
    {
        InnerReady = true;
        foreach (Form form in Application.OpenForms)
            if (form.Text == "pbi-linux nested document test")
                form.BeginInvoke(new MethodInvoker(form.Close));
    }
}

class NestedDocumentProbe
{
    [STAThread]
    static int Main()
    {
        int code = 1;
        using (var form = new Form { Text = "pbi-linux nested document host", Width = 480, Height = 200 })
        using (var browser = new WebBrowser { Dock = DockStyle.Fill, ScriptErrorsSuppressed = true })
        using (var deadline = new Timer { Interval = 30000 })
        {
            var host = new NestedDocumentHost(form);
            browser.ObjectForScripting = host;
            form.Controls.Add(browser);
            deadline.Tick += delegate { deadline.Stop(); Console.WriteLine("FAIL outer page never finished: " + host.Result); form.Close(); };
            form.Shown += delegate {
                deadline.Start();
                browser.DocumentText = "<html><body>outer<script>" +
                    "setTimeout(function(){window.external.OpenNested();document.title='done';},0);" +
                    "</script></body></html>";
            };
            browser.DocumentTitleChanged += delegate {
                if (browser.DocumentTitle != "done") return;
                deadline.Stop();
                Console.WriteLine((host.InnerReady ? "PASS " : "FAIL ") + host.Result);
                code = host.InnerReady ? 0 : 1;
                form.BeginInvoke(new MethodInvoker(form.Close));
            };
            Application.Run(form);
        }
        return code;
    }
}
