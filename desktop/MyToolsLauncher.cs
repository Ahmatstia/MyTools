using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

namespace MyToolsDesktop
{
    static class Program
    {
        private const string MutexName = "Local\\MyToolsDesktopApp_SingleInstance";

        [STAThread]
        static void Main()
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            bool createdNew;
            using (var mutex = new Mutex(true, MutexName, out createdNew))
            {
                string rootDir = ResolveRootDir();
                if (rootDir == null)
                {
                    MessageBox.Show(
                        "Folder project MyTools (.venv / apps/web) tidak ditemukan.\n" +
                        "Pastikan MyTools.exe berada di folder utama MyTools.",
                        "MyTools",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error
                    );
                    return;
                }

                int port = ResolvePort();
                string baseUrl = "http://127.0.0.1:" + port + "/";
                string healthUrl = "http://127.0.0.1:" + port + "/api/health";

                if (!createdNew)
                {
                    // Instance sudah berjalan di System Tray: langsung buka/fokuskan jendela MyTools.
                    if (IsServerReady(healthUrl))
                    {
                        LaunchAppWindow(rootDir, baseUrl);
                    }
                    else
                    {
                        MessageBox.Show(
                            "MyTools sedang dalam proses mulai di System Tray. Tunggu beberapa detik.",
                            "MyTools",
                            MessageBoxButtons.OK,
                            MessageBoxIcon.Information
                        );
                    }
                    return;
                }

                var context = new MyToolsAppContext(rootDir, port, baseUrl, healthUrl);
                Application.Run(context);
            }
        }

        internal static string ResolveRootDir()
        {
            string exeDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
            if (LooksLikeRoot(exeDir)) return exeDir;

            DirectoryInfo parent = Directory.GetParent(exeDir);
            if (parent != null && LooksLikeRoot(parent.FullName)) return parent.FullName;

            return null;
        }

        private static bool LooksLikeRoot(string dir)
        {
            return Directory.Exists(Path.Combine(dir, "apps", "web")) &&
                   Directory.Exists(Path.Combine(dir, ".venv"));
        }

        internal static int ResolvePort()
        {
            string envPort = Environment.GetEnvironmentVariable("MYTOOLS_PORT");
            int parsed;
            if (!string.IsNullOrWhiteSpace(envPort) && int.TryParse(envPort, out parsed) && parsed > 0 && parsed <= 65535)
            {
                return parsed;
            }
            return 7860;
        }

        internal static bool IsServerReady(string healthUrl)
        {
            try
            {
                var req = (HttpWebRequest)WebRequest.Create(healthUrl);
                req.Method = "GET";
                req.Timeout = 1000;
                req.ReadWriteTimeout = 1000;
                req.Proxy = null;
                using (var resp = (HttpWebResponse)req.GetResponse())
                {
                    return (int)resp.StatusCode >= 200 && (int)resp.StatusCode < 300;
                }
            }
            catch
            {
                return false;
            }
        }

        internal static string FindBrowserExecutable()
        {
            string programFiles = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
            string programFilesX86 = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86);
            string localAppData = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);

            string[] candidates = new[]
            {
                Path.Combine(programFiles, "Google", "Chrome", "Application", "chrome.exe"),
                Path.Combine(programFilesX86, "Google", "Chrome", "Application", "chrome.exe"),
                Path.Combine(localAppData, "Google", "Chrome", "Application", "chrome.exe"),
                Path.Combine(programFilesX86, "Microsoft", "Edge", "Application", "msedge.exe"),
                Path.Combine(programFiles, "Microsoft", "Edge", "Application", "msedge.exe"),
            };

            foreach (string path in candidates)
            {
                if (!string.IsNullOrEmpty(path) && File.Exists(path))
                {
                    return path;
                }
            }
            return null;
        }

        internal static Process LaunchAppWindow(string rootDir, string targetUrl)
        {
            string browser = FindBrowserExecutable();
            if (browser == null)
            {
                MessageBox.Show(
                    "Google Chrome atau Microsoft Edge tidak ditemukan di komputer ini.",
                    "MyTools",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return null;
            }

            string profileDir = Path.Combine(rootDir, "data", "desktop-profile");
            Directory.CreateDirectory(profileDir);

            string args = string.Format(
                "--app=\"{0}\" --user-data-dir=\"{1}\" --no-first-run --no-default-browser-check --disable-background-mode --window-size=1360,860",
                targetUrl,
                profileDir
            );

            var psi = new ProcessStartInfo
            {
                FileName = browser,
                Arguments = args,
                WorkingDirectory = rootDir,
                UseShellExecute = false
            };

            return Process.Start(psi);
        }
    }

    sealed class SplashForm : Form
    {
        private readonly Label _statusLabel;

        public SplashForm(Icon appIcon)
        {
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.CenterScreen;
            ClientSize = new Size(370, 134);
            BackColor = Color.FromArgb(255, 255, 255);
            ShowInTaskbar = true;
            Text = "MyTools";
            if (appIcon != null) Icon = appIcon;

            var accentBar = new Panel
            {
                Dock = DockStyle.Top,
                Height = 5,
                BackColor = Color.FromArgb(13, 148, 136)
            };

            if (appIcon != null)
            {
                var logoBox = new PictureBox
                {
                    Size = new Size(52, 52),
                    Location = new Point(24, 34),
                    SizeMode = PictureBoxSizeMode.Zoom,
                    Image = new Icon(appIcon, 48, 48).ToBitmap()
                };
                Controls.Add(logoBox);
            }

            int textX = appIcon != null ? 90 : 26;

            var titleLabel = new Label
            {
                Text = "MyTools",
                Font = new Font("Segoe UI", 16f, FontStyle.Bold),
                ForeColor = Color.FromArgb(23, 33, 30),
                AutoSize = true,
                Location = new Point(textX, 26)
            };

            var subtitleLabel = new Label
            {
                Text = "Studio lokal untuk media, dokumen, dan PC",
                Font = new Font("Segoe UI", 8.5f, FontStyle.Regular),
                ForeColor = Color.FromArgb(105, 119, 114),
                AutoSize = true,
                Location = new Point(textX + 2, 58)
            };

            _statusLabel = new Label
            {
                Text = "Menyiapkan server lokal…",
                Font = new Font("Segoe UI", 9f, FontStyle.Regular),
                ForeColor = Color.FromArgb(13, 148, 136),
                AutoSize = true,
                Location = new Point(textX + 2, 88)
            };

            Controls.Add(accentBar);
            Controls.Add(titleLabel);
            Controls.Add(subtitleLabel);
            Controls.Add(_statusLabel);
        }

        public void SetStatus(string text)
        {
            if (IsDisposed) return;
            if (InvokeRequired)
            {
                BeginInvoke((Action)(() => SetStatus(text)));
                return;
            }
            _statusLabel.Text = text;
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            using (var pen = new Pen(Color.FromArgb(220, 228, 223), 1))
            {
                e.Graphics.DrawRectangle(pen, 0, 0, ClientSize.Width - 1, ClientSize.Height - 1);
            }
        }
    }

    sealed class MyToolsAppContext : ApplicationContext
    {
        private readonly string _rootDir;
        private readonly int _port;
        private readonly string _baseUrl;
        private readonly string _healthUrl;
        private readonly string _trayPrefPath;
        private readonly Icon _appIcon;
        private readonly NotifyIcon _trayIcon;
        private readonly ToolStripMenuItem _statusMenuItem;
        private readonly ToolStripMenuItem _keepInTrayMenuItem;
        private readonly SynchronizationContext _uiContext;

        private SplashForm _splash;
        private Process _backendProcess;
        private Process _browserProcess;
        private System.Threading.Timer _watchdogTimer;
        private bool _startedBackendByUs;
        private bool _keepInTray;
        private bool _shownTrayBalloon;
        private bool _shuttingDown;
        private int _restartingBackend;
        private int _watchdogTicks;
        private readonly Dictionary<string, DateTime> _alertCooldowns = new Dictionary<string, DateTime>();

        public MyToolsAppContext(string rootDir, int port, string baseUrl, string healthUrl)
        {
            _rootDir = rootDir;
            _port = port;
            _baseUrl = baseUrl;
            _healthUrl = healthUrl;
            _trayPrefPath = Path.Combine(_rootDir, "data", "desktop-tray.conf");
            _keepInTray = LoadKeepInTrayPreference();
            _uiContext = SynchronizationContext.Current ?? new WindowsFormsSynchronizationContext();

            string iconPath = Path.Combine(_rootDir, "desktop", "mytools.ico");
            if (File.Exists(iconPath))
            {
                _appIcon = new Icon(iconPath);
            }
            else
            {
                _appIcon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            }

            var menu = new ContextMenuStrip();

            _statusMenuItem = new ToolStripMenuItem("Status: Memulai server lokal…")
            {
                Enabled = false
            };
            menu.Items.Add(_statusMenuItem);
            menu.Items.Add(new ToolStripSeparator());

            var openMainItem = new ToolStripMenuItem("Buka Jendela MyTools", null, (s, e) => OpenUrl(_baseUrl));
            openMainItem.Font = new Font(openMainItem.Font, FontStyle.Bold);
            menu.Items.Add(openMainItem);
            menu.Items.Add("Unduh Media", null, (s, e) => OpenUrl(_baseUrl + "unduh-media/"));
            menu.Items.Add("AdBlock & Browser Aman", null, (s, e) => OpenUrl(_baseUrl + "adblock/"));
            menu.Items.Add("Kesehatan & Monitor PC", null, (s, e) => OpenUrl(_baseUrl + "kesehatan-pc/"));

            menu.Items.Add(new ToolStripSeparator());
            menu.Items.Add("Buka Folder Output", null, (s, e) => OpenOutputsFolder());
            menu.Items.Add("Lihat Log Backend", null, (s, e) => OpenBackendLog());
            menu.Items.Add("Restart Server Lokal", null, (s, e) => RestartBackendAsync());

            menu.Items.Add(new ToolStripSeparator());
            _keepInTrayMenuItem = new ToolStripMenuItem("Tetap aktif di System Tray saat jendela ditutup")
            {
                CheckOnClick = true,
                Checked = _keepInTray
            };
            _keepInTrayMenuItem.CheckedChanged += (s, e) =>
            {
                _keepInTray = _keepInTrayMenuItem.Checked;
                SaveKeepInTrayPreference(_keepInTray);
            };
            menu.Items.Add(_keepInTrayMenuItem);
            menu.Items.Add("Keluar MyTools", null, (s, e) => ShutdownAndExit());

            _trayIcon = new NotifyIcon
            {
                Icon = _appIcon,
                Text = "MyTools — Memulai server…",
                ContextMenuStrip = menu,
                Visible = true
            };
            _trayIcon.DoubleClick += (s, e) => OpenUrl(_baseUrl);

            _splash = new SplashForm(_appIcon);
            _splash.Show();

            ThreadPool.QueueUserWorkItem(_ => StartUpSequence());
        }

        private bool LoadKeepInTrayPreference()
        {
            try
            {
                if (File.Exists(_trayPrefPath))
                {
                    string val = File.ReadAllText(_trayPrefPath).Trim().ToLowerInvariant();
                    if (val == "0" || val == "false") return false;
                }
            }
            catch { }
            return true;
        }

        private void SaveKeepInTrayPreference(bool keep)
        {
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(_trayPrefPath));
                File.WriteAllText(_trayPrefPath, keep ? "1" : "0");
            }
            catch { }
        }

        private void UpdateTrayStatus(bool online, string detail)
        {
            if (_shuttingDown) return;
            _uiContext.Post(_ =>
            {
                if (_shuttingDown) return;
                string prefix = online ? "● " : "○ ";
                _statusMenuItem.Text = prefix + detail;
                string tip = "MyTools — " + (online ? ("Aktif (127.0.0.1:" + _port + ")") : detail);
                if (tip.Length > 63) tip = tip.Substring(0, 63);
                try { _trayIcon.Text = tip; } catch { }
            }, null);
        }

        private void ShowBalloon(string title, string message, ToolTipIcon icon)
        {
            if (_shuttingDown) return;
            _uiContext.Post(_ =>
            {
                if (_shuttingDown) return;
                try
                {
                    _trayIcon.BalloonTipTitle = title;
                    _trayIcon.BalloonTipText = message;
                    _trayIcon.BalloonTipIcon = icon;
                    _trayIcon.ShowBalloonTip(2800);
                }
                catch { }
            }, null);
        }

        private void StartUpSequence()
        {
            try
            {
                string indexHtml = Path.Combine(_rootDir, "apps", "web", "out", "index.html");
                if (!File.Exists(indexHtml))
                {
                    FailAndExit(
                        "Build frontend lokal (apps\\web\\out\\index.html) belum tersedia.\n" +
                        "Jalankan terlebih dahulu: npm --prefix apps/web run build:local"
                    );
                    return;
                }

                if (!Program.IsServerReady(_healthUrl))
                {
                    _splash.SetStatus("Menyalakan backend Python lokal…");
                    UpdateTrayStatus(false, "Menyalakan backend Python…");
                    if (!StartBackend())
                    {
                        FailAndExit(
                            "Gagal menjalankan backend Python.\n" +
                            "Pastikan .venv sudah terpasang dengan menjalankan setup.ps1."
                        );
                        return;
                    }

                    bool ready = false;
                    for (int i = 0; i < 180; i++)
                    {
                        if (_shuttingDown) return;
                        if (Program.IsServerReady(_healthUrl))
                        {
                            ready = true;
                            break;
                        }
                        if (_backendProcess != null && _backendProcess.HasExited)
                        {
                            FailAndExit(
                                "Backend berhenti sebelum siap (exit code " + _backendProcess.ExitCode + ").\n" +
                                "Periksa log di data\\desktop-backend.log atau data\\app.log untuk detail."
                            );
                            return;
                        }
                        Thread.Sleep(250);
                    }

                    if (!ready)
                    {
                        FailAndExit(
                            "Backend tidak merespons di port " + _port + ".\n" +
                            "Periksa data\\desktop-backend.log atau pastikan port tidak dipakai aplikasi lain."
                        );
                        return;
                    }
                }

                UpdateTrayStatus(true, "Server Aktif (127.0.0.1:" + _port + ")");
                _splash.SetStatus("Membuka jendela MyTools…");
                _uiContext.Post(_ => LaunchMainWindow(), null);
            }
            catch (Exception ex)
            {
                FailAndExit("Terjadi kesalahan saat memulai MyTools:\n" + ex.Message);
            }
        }

        private bool StartBackend()
        {
            string python = Path.Combine(_rootDir, ".venv", "Scripts", "python.exe");
            if (!File.Exists(python)) return false;

            var psi = new ProcessStartInfo
            {
                FileName = python,
                Arguments = "-m removebg.api",
                WorkingDirectory = _rootDir,
                UseShellExecute = false,
                CreateNoWindow = true,
                WindowStyle = ProcessWindowStyle.Hidden,
                RedirectStandardOutput = true,
                RedirectStandardError = true
            };
            psi.EnvironmentVariables["MYTOOLS_OPEN_BROWSER"] = "0";
            psi.EnvironmentVariables["HF_HUB_DISABLE_TELEMETRY"] = "1";
            psi.EnvironmentVariables["MYTOOLS_PORT"] = _port.ToString();
            psi.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";

            _backendProcess = Process.Start(psi);
            if (_backendProcess == null) return false;

            string logPath = Path.Combine(_rootDir, "data", "desktop-backend.log");
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(logPath));
                File.WriteAllText(logPath, "[" + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "] Starting MyTools backend...\r\n");
            }
            catch { }

            object logLock = new object();
            DataReceivedEventHandler appendLog = (s, e) =>
            {
                if (string.IsNullOrEmpty(e.Data)) return;
                lock (logLock)
                {
                    try { File.AppendAllText(logPath, e.Data + "\r\n"); } catch { }
                }
            };

            // Drain stdout/stderr asynchronously so pipe buffers never block uvicorn/libraries.
            _backendProcess.OutputDataReceived += appendLog;
            _backendProcess.ErrorDataReceived += appendLog;
            _backendProcess.BeginOutputReadLine();
            _backendProcess.BeginErrorReadLine();

            _startedBackendByUs = true;
            return true;
        }

        private void StartWatchdog()
        {
            if (_watchdogTimer != null) return;
            _watchdogTimer = new System.Threading.Timer(_ =>
            {
                if (_shuttingDown) return;
                if (Program.IsServerReady(_healthUrl))
                {
                    UpdateTrayStatus(true, "Server Aktif (127.0.0.1:" + _port + ")");
                    if (++_watchdogTicks % 12 == 1)
                    {
                        PollHealthAlerts();
                    }
                    return;
                }
                UpdateTrayStatus(false, "Memulihkan server lokal…");
                if (Interlocked.Exchange(ref _restartingBackend, 1) == 1) return;
                try
                {
                    if (_shuttingDown) return;
                    if (_backendProcess == null || _backendProcess.HasExited)
                    {
                        StartBackend();
                    }
                }
                catch { }
                finally
                {
                    Interlocked.Exchange(ref _restartingBackend, 0);
                }
            }, null, 5000, 5000);
        }

        private void PollHealthAlerts()
        {
            try
            {
                var req = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + _port + "/api/pc-health/alerts");
                req.Method = "GET";
                req.Timeout = 2000;
                req.ReadWriteTimeout = 2000;
                req.Proxy = null;
                string json;
                using (var resp = (HttpWebResponse)req.GetResponse())
                using (var reader = new StreamReader(resp.GetResponseStream()))
                {
                    json = reader.ReadToEnd();
                }
                if (string.IsNullOrEmpty(json) || json.IndexOf("\"count\":0", StringComparison.Ordinal) >= 0) return;

                var matches = Regex.Matches(
                    json,
                    "\"id\":\"([^\"]+)\",\"severity\":\"([^\"]+)\",\"title\":\"([^\"]+)\",\"message\":\"([^\"]+)\""
                );
                DateTime now = DateTime.UtcNow;
                foreach (Match m in matches)
                {
                    string id = m.Groups[1].Value;
                    string severity = m.Groups[2].Value;
                    string title = Regex.Unescape(m.Groups[3].Value);
                    string message = Regex.Unescape(m.Groups[4].Value);
                    DateTime last;
                    if (_alertCooldowns.TryGetValue(id, out last) && (now - last).TotalMinutes < 30) continue;
                    _alertCooldowns[id] = now;
                    ShowBalloon(
                        "MyTools · " + title,
                        message,
                        severity == "critical" ? ToolTipIcon.Error : ToolTipIcon.Warning
                    );
                    break;
                }
            }
            catch { }
        }

        private void RestartBackendAsync()
        {
            if (_shuttingDown) return;
            ThreadPool.QueueUserWorkItem(_ =>
            {
                if (Interlocked.Exchange(ref _restartingBackend, 1) == 1) return;
                try
                {
                    UpdateTrayStatus(false, "Memulai ulang server…");
                    StopBackendTree();
                    _startedBackendByUs = false;
                    if (StartBackend())
                    {
                        for (int i = 0; i < 80; i++)
                        {
                            if (_shuttingDown) return;
                            if (Program.IsServerReady(_healthUrl))
                            {
                                UpdateTrayStatus(true, "Server Aktif (127.0.0.1:" + _port + ")");
                                ShowBalloon("MyTools", "Server lokal berhasil dimulai ulang dan siap digunakan.", ToolTipIcon.Info);
                                return;
                            }
                            Thread.Sleep(250);
                        }
                    }
                    UpdateTrayStatus(false, "Server gagal dimulai ulang");
                    ShowBalloon("MyTools", "Gagal memulai ulang server lokal. Cek data\\desktop-backend.log.", ToolTipIcon.Warning);
                }
                catch { }
                finally
                {
                    Interlocked.Exchange(ref _restartingBackend, 0);
                }
            });
        }

        private void LaunchMainWindow()
        {
            if (_splash != null && !_splash.IsDisposed)
            {
                _splash.Close();
                _splash.Dispose();
                _splash = null;
            }

            StartWatchdog();
            AttachBrowserProcess(Program.LaunchAppWindow(_rootDir, _baseUrl));
        }

        private void AttachBrowserProcess(Process proc)
        {
            if (proc == null)
            {
                if (!_keepInTray) ShutdownAndExit();
                return;
            }

            _browserProcess = proc;
            try
            {
                proc.EnableRaisingEvents = true;
                proc.Exited += (s, e) =>
                {
                    _uiContext.Post(_ =>
                    {
                        if (_shuttingDown) return;
                        if (_keepInTray)
                        {
                            if (!_shownTrayBalloon)
                            {
                                _shownTrayBalloon = true;
                                ShowBalloon(
                                    "MyTools aktif di System Tray",
                                    "Server tetap berjalan untuk ekstensi Chrome & buka cepat. Klik ganda ikon atau klik kanan → Keluar.",
                                    ToolTipIcon.Info
                                );
                            }
                        }
                        else
                        {
                            ShutdownAndExit();
                        }
                    }, null);
                };
            }
            catch
            {
                // Fallback jika proses langsung keluar (mis. diteruskan ke instance browser existing).
            }
        }

        private void OpenUrl(string targetUrl)
        {
            if (_shuttingDown) return;
            AttachBrowserProcess(Program.LaunchAppWindow(_rootDir, targetUrl));
        }

        private void OpenOutputsFolder()
        {
            string outputsDir = Path.Combine(_rootDir, "data", "outputs");
            Directory.CreateDirectory(outputsDir);
            Process.Start("explorer.exe", outputsDir);
        }

        private void OpenBackendLog()
        {
            string logPath = Path.Combine(_rootDir, "data", "desktop-backend.log");
            if (!File.Exists(logPath))
            {
                logPath = Path.Combine(_rootDir, "data", "app.log");
            }
            if (File.Exists(logPath))
            {
                Process.Start("notepad.exe", logPath);
            }
            else
            {
                MessageBox.Show("Belum ada file log backend.", "MyTools", MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
        }

        private void FailAndExit(string message)
        {
            _uiContext.Post(_ =>
            {
                if (_splash != null && !_splash.IsDisposed)
                {
                    _splash.Close();
                    _splash.Dispose();
                    _splash = null;
                }
                MessageBox.Show(message, "MyTools", MessageBoxButtons.OK, MessageBoxIcon.Error);
                ShutdownAndExit();
            }, null);
        }

        private void ShutdownAndExit()
        {
            if (_shuttingDown) return;
            _shuttingDown = true;

            try
            {
                if (_watchdogTimer != null)
                {
                    _watchdogTimer.Dispose();
                    _watchdogTimer = null;
                }
            }
            catch { }

            try
            {
                if (_splash != null && !_splash.IsDisposed)
                {
                    _splash.Close();
                    _splash.Dispose();
                    _splash = null;
                }
            }
            catch { }

            try
            {
                if (_browserProcess != null && !_browserProcess.HasExited)
                {
                    _browserProcess.CloseMainWindow();
                }
            }
            catch { }

            StopBackendTree();

            try
            {
                _trayIcon.Visible = false;
                _trayIcon.Dispose();
            }
            catch { }

            try
            {
                if (_appIcon != null) _appIcon.Dispose();
            }
            catch { }

            ExitThread();
        }

        private void StopBackendTree()
        {
            if (!_startedBackendByUs || _backendProcess == null) return;
            try
            {
                if (!_backendProcess.HasExited)
                {
                    // Hentikan seluruh process tree backend (termasuk worker FFmpeg bila ada).
                    var killer = new ProcessStartInfo
                    {
                        FileName = "taskkill.exe",
                        Arguments = "/PID " + _backendProcess.Id + " /T /F",
                        UseShellExecute = false,
                        CreateNoWindow = true,
                        WindowStyle = ProcessWindowStyle.Hidden
                    };
                    using (var p = Process.Start(killer))
                    {
                        if (p != null) p.WaitForExit(3000);
                    }
                }
            }
            catch
            {
                try
                {
                    if (!_backendProcess.HasExited) _backendProcess.Kill();
                }
                catch { }
            }
        }
    }
}
