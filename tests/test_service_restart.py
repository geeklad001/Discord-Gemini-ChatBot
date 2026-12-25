"""Exercise the Windows launcher against isolated, short-lived Python workers."""

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PANEL_TEST = r"""
. .\scripts\service_panel.ps1
function Wait-PanelUpdate {
    do {
        Update-Panel
        Start-Sleep -Milliseconds 100
    } while ($state.Job -or $state.Pending)
    if (!$window.FindName('Rows').IsEnabled) { throw $notice.Text }
}
Wait-PanelUpdate
if ($rows.community.Start.IsEnabled -or $allButton.Visibility -ne 'Collapsed' -or !$rows.main.Start.IsEnabled) {
    throw 'Expected main to work without a second account'
}
$rows.main.Start.RaiseEvent([Windows.RoutedEventArgs]::new([Windows.Controls.Button]::ClickEvent))
Wait-PanelUpdate
if ($rows.main.Stop.Visibility -ne 'Visible' -or $rows.f5.Stop.Visibility -eq 'Visible') {
    throw 'Expected only the primary service to start'
}
Start-PanelJob 'Stop' 'main'
Wait-PanelUpdate
if ($rows.main.Stop.Visibility -ne 'Collapsed') { throw 'Stop failed' }
"""

WORKER = """
import os, socket, sys, time
from pathlib import Path
name = "community" if "--profile=community" in sys.argv else "main"
if Path(sys.argv[0]).name == "tts_server.py":
    name = "f5"
    listener = socket.socket()
    listener.bind(("127.0.0.1", PORT))
    listener.listen()
    listener.settimeout(0.05)
Path(name + ".pid").write_text(str(os.getpid()))
deadline = time.monotonic() + 120
while time.monotonic() < deadline and not Path("finish").exists():
    if name == "f5":
        try:
            listener.accept()[0].close()
        except TimeoutError:
            pass
    else:
        time.sleep(0.05)
"""


@unittest.skipUnless(os.name == "nt" and shutil.which("powershell.exe"), "Windows PowerShell required")
class ServiceRestartTests(unittest.TestCase):
    def test_optional_log_monitor(self):
        with tempfile.TemporaryDirectory(prefix="log test ") as tmp:
            root = Path(tmp)
            scripts = root / "scripts"
            scripts.mkdir()
            for name in ("service_panel.ps1", "service_monitor.ps1"):
                shutil.copy(ROOT / "scripts" / name, scripts)
            test = root / "monitor.ps1"
            test.write_text(r"""
. .\scripts\service_panel.ps1
if ($monitor.Window -or $monitor.Readers.Count) { throw 'Should start closed' }
New-LogMonitor
Update-LogMonitor
if ($monitor.Readers.Count) { throw 'Unexpected sources' }
$dir = [IO.Directory]::CreateDirectory("$root\data\service-logs\first").FullName
[IO.File]::WriteAllText("$dir\main.out.log", '主頻道訊息')
[IO.File]::WriteAllText("$dir\community.err.log", 'second')
[IO.File]::WriteAllText("$dir\f5.out.log", 'third')
$monitor.Rescan = [DateTime]::MinValue
Update-LogMonitor
if ($monitor.Readers.Count -ne 3 -or $monitor.Box.Text -notmatch 'stderr.*second' -or
    $monitor.Box.Text -notmatch '主頻道訊息' -or $monitor.Box.Text -notmatch 'third') { throw 'Missing streams' }
$monitor.Picker.SelectedIndex = 1
if ($monitor.Readers.Count -ne 1 -or $monitor.Box.Text -match 'second|third') { throw 'Filter failed' }
$monitor.Pause.IsChecked = $true
[IO.File]::AppendAllText("$dir\main.out.log", 'later')
Update-LogMonitor
if ($monitor.Box.Text -match 'later') { throw 'Pause failed' }
$monitor.Pause.IsChecked = $false
Update-LogMonitor
if ($monitor.Box.Text -notmatch 'later') { throw 'Resume failed' }
$next = [IO.Directory]::CreateDirectory("$root\data\service-logs\second").FullName
[IO.File]::WriteAllText("$next\main.out.log", 'new-log')
$monitor.Rescan = [DateTime]::MinValue
Update-LogMonitor
if ($monitor.Box.Text -notmatch 'new-log') { throw 'Rotation failed' }
$utf8dir = [IO.Directory]::CreateDirectory("$root\data\service-logs\third").FullName
$prefix = ('中' * 4000) + "`n" + ('尾端中文訊息測試' + "`n")
$utf8NoBom = [Text.UTF8Encoding]::new($false)
[IO.File]::WriteAllText("$utf8dir\main.out.log", $prefix, $utf8NoBom)
$monitor.Box.Clear()
$monitor.Rescan = [DateTime]::MinValue
Update-LogMonitor
if ($monitor.Box.Text -notmatch '尾端中文訊息測試') { throw 'UTF-8 tail missing' }
if ($monitor.Box.Text.Contains([char]0xFFFD)) { throw 'UTF-8 mojibake detected' }
$monitor.Window.Close()
if ($monitor.Window -or $monitor.Readers.Count) { throw 'Cleanup failed' }
""", encoding="utf-8-sig")
            subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-File", test], cwd=root, timeout=20, check=True)

    def test_windowless_entry(self):
        with tempfile.TemporaryDirectory(prefix="控制台 test ") as tmp:
            root = Path(tmp)
            scripts = root / "scripts"
            scripts.mkdir()
            launcher = shutil.copy(ROOT / "開啟機器人控制台.pyw", root)
            (scripts / "services.ps1").touch()
            (scripts / "service_monitor.ps1").touch()
            (scripts / "service_panel.ps1").write_text(
                """Add-Type -Name ConsoleProbe -Namespace Test -MemberDefinition '
                    [DllImport("kernel32.dll")] public static extern IntPtr GetConsoleWindow();'
                [IO.File]::WriteAllText("$PSScriptRoot\\handle.txt", [Test.ConsoleProbe]::GetConsoleWindow().ToString())
                """, encoding="ascii",
            )
            subprocess.run([Path(sys.executable).with_name("pythonw.exe"), launcher], cwd=scripts, timeout=20, check=True)
            self.assertEqual((scripts / "handle.txt").read_text(), "0")

    def test_batch_entry_from_unrelated_working_directory(self):
        # Exercise cmd.exe parsing, including the actual checkout's line endings.
        with tempfile.TemporaryDirectory(prefix="控制台 test ") as tmp:
            root = Path(tmp)
            scripts = root / "scripts"
            scripts.mkdir()
            batch = shutil.copy(ROOT / "scripts" / "控制台除錯.bat", scripts)
            for code in (0, 1):
                (scripts / "service_panel.ps1").write_text(
                    f"Write-Output 'panel-started'\nexit {code}\n", encoding="ascii"
                )
                result = subprocess.run(
                    [os.environ["COMSPEC"], "/d", "/c", batch], cwd=root,
                    capture_output=True, input=b"\r\n", timeout=15,
                )
                self.assertIn(b"panel-started", result.stdout, result.stderr)
                self.assertEqual(result.returncode, code)
                if code:
                    self.assertIn("控制台無法開啟".encode(), result.stdout)

    def test_restart_scope_and_preflight(self):
        with tempfile.TemporaryDirectory(prefix="restart test ") as tmp:
            root = Path(tmp)
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = str(probe.getsockname()[1])
            for env in (".venv", ".venv_tts"):
                subprocess.run([sys.executable, "-m", "venv", "--without-pip", root / env], check=True)
            script = root / "scripts" / "services.ps1"
            script.parent.mkdir()
            source = (ROOT / "scripts" / "services.ps1").read_text(encoding="utf8")
            script.write_text(source.replace("9880", port), encoding="utf8")
            (root / "services").mkdir()
            for entry in ("bot.py", "services/tts_server.py"):
                (root / entry).write_text(WORKER.replace("PORT", port), encoding="utf8")
            profile = root / ".env.community"
            (root / ".env").touch()

            def restart(target, *extra, success=True):
                # Background processes can inherit a pipe and keep communicate() waiting.
                with tempfile.TemporaryFile(dir=root) as log:
                    result = subprocess.run(
                        ["powershell.exe", "-NoProfile", "-File", script, "-Action", "Restart", "-Service", target, *extra],
                        cwd=root, stdout=log, stderr=subprocess.STDOUT, timeout=35,
                    )
                    log.seek(0)
                    output = log.read()
                self.assertEqual(result.returncode == 0, success, output)
                return output

            def workers():
                return {f.stem: int(f.read_text()) for f in root.glob("*.pid") if f.stat().st_size}

            try:
                shutil.copy(ROOT / "scripts" / "service_panel.ps1", script.parent)
                shutil.copy(ROOT / "scripts" / "service_monitor.ps1", script.parent)
                (root / "panel_test.ps1").write_text(PANEL_TEST, encoding="utf8")
                subprocess.run(
                    ["powershell.exe", "-NoProfile", "-STA", "-File", root / "panel_test.ps1"],
                    cwd=root, timeout=40, check=True,
                )
                self.assertEqual(set(workers()), {"main"})
                (root / "main.pid").unlink()
                profile.touch()
                with socket.socket() as other:
                    other.bind(("127.0.0.1", int(port)))
                    other.listen()
                    self.assertIn(b"unmanaged process", restart("all", success=False))
                    self.assertFalse(workers())
                previous = {}
                targets = {"f5", "main", "community"}
                for target in ("all", "main", "community", "f5", "all"):
                    started = time.monotonic()
                    restart(target)
                    expected = targets if target == "all" else {target}
                    deadline = time.monotonic() + 5
                    while True:
                        current = workers()
                        changed = {k for k in current if current[k] != previous.get(k)}
                        if changed == expected or time.monotonic() >= deadline:
                            break
                        time.sleep(0.1)
                    self.assertEqual(changed, expected)
                    if target in ("main", "community"):
                        self.assertLess(time.monotonic() - started, 15.0)
                    previous = current
                self.assertIn(b"would stop", restart("all", "-Preview"))
                profile.rename(root / "missing-profile")
                restart("all", success=False)
                (root / "missing-profile").rename(profile)
                self.assertEqual(restart("all", "-Preview").count(b"would stop"), 3)
                self.assertEqual(workers(), previous)
            finally:
                (root / "finish").touch()
                time.sleep(0.6)
