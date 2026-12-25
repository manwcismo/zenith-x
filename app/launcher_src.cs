using System;
using System.Diagnostics;
using System.IO;

class QwenLauncher
{
    [STAThread]
    static void Main()
    {
        string appDir = @"C:\qwen\app";
        string pyw = @"C:\Users\owner\miniconda3\pythonw.exe";
        string script = Path.Combine(appDir, "QwenApp.py");

        if (!File.Exists(pyw) || !File.Exists(script))
        {
            System.Windows.Forms.MessageBox.Show(
                "找不到启动组件：\n" + pyw + "\n" + script,
                "Qwen 助手", System.Windows.Forms.MessageBoxButtons.OK,
                System.Windows.Forms.MessageBoxIcon.Error);
            return;
        }

        ProcessStartInfo psi = new ProcessStartInfo();
        psi.FileName = pyw;
        psi.Arguments = "\"" + script + "\"";
        psi.WorkingDirectory = appDir;
        psi.UseShellExecute = false;
        psi.CreateNoWindow = true;
        psi.WindowStyle = ProcessWindowStyle.Hidden;

        Process.Start(psi);
    }
}
