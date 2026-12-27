import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Ports the real tunnel never uses, so these checks cannot touch it.
PORT = 59322


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TunnelTrayTests(unittest.TestCase):
    """Runs the real tray icon against a decoy tunnel process."""

    def setUp(self):
        self.scratch = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.scratch, ignore_errors=True)
        (self.scratch / "scripts").mkdir()
        for name in ("scripts/tunnel-tray.ps1", "scripts/stop-tunnel.ps1", "video-redes.ico", "video-redes-off.ico"):
            shutil.copy(ROOT / name, self.scratch / name)
        self.pid_file, self.url_file = self.scratch / ".tunnel_pid", self.scratch / ".tunnel_url"

    def start(self, args):
        proc = subprocess.Popen(args, cwd=self.scratch, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                                creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait, 10)
        self.addCleanup(subprocess.run, ["taskkill", "/f", "/t", "/pid", str(proc.pid)], capture_output=True)
        return proc

    def start_tunnel(self, opened=True):
        (self.scratch / "home_tunnel.py").write_text(
            "import os, time\nopen('.tunnel_pid', 'w').write(str(os.getpid()))\n"
            + ("open('.tunnel_url', 'w').write('https://example.com')\n" if opened else "")
            + "time.sleep(60)\n", encoding="utf-8")
        tunnel = self.start([sys.executable, "-u", "home_tunnel.py"])
        deadline = time.monotonic() + 10
        while not (self.url_file if opened else self.pid_file).exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        return tunnel

    def start_tray(self, on_tick=""):
        # Dot-sourced, so this timer sees the tray's own $menu, $notify and $state.
        script = ("Add-Type -AssemblyName System.Windows.Forms; $clicked = @{ n = 0 }; "
                  "$probe = New-Object System.Windows.Forms.Timer; $probe.Interval = 300; "
                  f"$probe.Add_Tick({{ {on_tick} }}); $probe.Start(); "
                  f". '{self.scratch / 'scripts' / 'tunnel-tray.ps1'}' -Port {PORT}")
        return self.start(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script])

    CLICK_OFF = ("$off = $menu.Items | Where-Object { $_.Text -like 'Apagar*' }; "
                 "if ($notify.Text -like '*abierto*' -and $off.Enabled -and $clicked.n -lt 1) "
                 "{ $clicked.n++; Write-Host \"icon: $($notify.Text)\"; $off.PerformClick() }")

    def finish(self, proc, seconds=30):
        try:
            return proc.communicate(timeout=seconds)[0]
        except subprocess.TimeoutExpired:
            self.fail("the process is still running")

    def test_the_menu_turns_the_tunnel_off_and_the_icon_goes_away(self):
        tunnel = self.start_tunnel()
        tray = self.start_tray(self.CLICK_OFF)
        self.assertIn("icon: Video Redes: t", self.finish(tray))
        self.assertEqual(tray.returncode, 0)
        self.finish(tunnel, 10)
        self.assertFalse(self.pid_file.exists() or self.url_file.exists())

    def test_the_icon_goes_away_when_the_tunnel_is_closed_elsewhere(self):
        tunnel = self.start_tunnel()
        tray = self.start_tray("if ($notify.Text -like '*abierto*' -and $clicked.n -lt 1) "
                               "{ $clicked.n++; [IO.File]::WriteAllText('seen', '') }")
        deadline = time.monotonic() + 15
        while not (self.scratch / "seen").exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertTrue((self.scratch / "seen").exists(), "the icon never showed the open tunnel")
        self.assertIsNone(tray.poll())
        subprocess.run(["taskkill", "/f", "/t", "/pid", str(tunnel.pid)], capture_output=True, check=True)
        self.finish(tray, 20)
        self.assertEqual(tray.returncode, 0)

    def test_a_failed_shutdown_keeps_the_icon_and_can_be_retried(self):
        self.start_tunnel()
        stop = self.scratch / "scripts" / "stop-tunnel.ps1"
        stop.write_text("param($Port)\nAdd-Content \"$PSScriptRoot\\calls\" x\n"
                        "if ((Get-Content \"$PSScriptRoot\\calls\").Count -lt 2) { exit 1 }\nexit 0\n", encoding="ascii")
        tray = self.start_tray(
            "$off = $menu.Items | Where-Object { $_.Text -like 'Apagar*' }; "
            "if ($clicked.n -eq 1 -and $off.Enabled) { Write-Host \"after failing: $($notify.Text)\" }; "
            "if ($clicked.n -lt 2 -and $off.Enabled -and $notify.Text -notlike '*Abriendo*') "
            "{ $clicked.n++; $off.PerformClick() }")
        output = self.finish(tray)
        self.assertIn("after failing: Video Redes: no se pudo", output)
        self.assertEqual(len((self.scratch / "scripts" / "calls").read_text().split()), 2)

    def fail_to_stop(self, on_tick=""):
        """A tray whose first shutdown failed; it keeps failing while "stuck" exists."""
        (self.scratch / "stuck").touch()
        (self.scratch / "scripts" / "stop-tunnel.ps1").write_text(
            "param($Port)\nif (Test-Path \"$PSScriptRoot\\..\\slow\") { Start-Sleep 4 }\n"
            "if (Test-Path \"$PSScriptRoot\\..\\stuck\") { exit 1 }\nexit 0\n", encoding="ascii")
        tray = self.start_tray(self.CLICK_OFF + "; if ($notify.Text -like '*no se pudo*') "
                               "{ [IO.File]::WriteAllText('failed', '') }; " + on_tick)
        deadline = time.monotonic() + 20
        while not (self.scratch / "failed").exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertTrue((self.scratch / "failed").exists(), "the failure was never shown")
        return tray

    def kill(self, proc):
        subprocess.run(["taskkill", "/f", "/t", "/pid", str(proc.pid)], capture_output=True, check=True)

    def test_after_a_failed_shutdown_the_icon_still_notices_the_tunnel_closing(self):
        tunnel = self.start_tunnel()
        tray = self.fail_to_stop()
        (self.scratch / "stuck").unlink()
        self.kill(tunnel)
        self.finish(tray, 20)
        self.assertEqual(tray.returncode, 0)

    def test_a_tunnel_opened_during_the_recheck_is_shown_as_open(self):
        tunnel = self.start_tunnel()
        tray = self.fail_to_stop("if ((Test-Path 'slow') -and $notify.Text -like '*apagando*') "
                                 "{ [IO.File]::WriteAllText('rechecking', '') }; "
                                 "if ((Test-Path 'rechecking') -and $notify.Text -like '*abierto*') "
                                 "{ Write-Host 'open again'; [System.Windows.Forms.Application]::Exit() }")
        (self.scratch / "slow").touch()
        self.kill(tunnel)
        deadline = time.monotonic() + 10
        while not (self.scratch / "rechecking").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue((self.scratch / "rechecking").exists(), "the tray never checked again")
        self.url_file.unlink()
        self.start_tunnel()
        self.assertIn("open again", self.finish(tray, 20))

    def test_a_tunnel_that_is_still_opening_is_not_shown_as_open(self):
        # Left over from a previous run that ended abruptly.
        self.url_file.write_text("https://old.example.com", encoding="utf-8")
        os.utime(self.url_file, (time.time() - 3600,) * 2)
        self.start_tunnel(opened=False)
        tray = self.start_tray("if ($clicked.n++ -eq 12) { Write-Host \"icon: $($notify.Text)\"; "
                               "[System.Windows.Forms.Application]::Exit() }")
        self.assertRegex(self.finish(tray), "icon: Video Redes: abriendo")

    def test_the_icon_can_start_before_the_tunnel(self):
        tray = self.start_tray("if ($clicked.n++ -eq 0) { [IO.File]::WriteAllText('ready', '') }; "
                               "if ($notify.Text -like '*abierto*') { Write-Host 'shown as open'; "
                               "[System.Windows.Forms.Application]::Exit() }")
        deadline = time.monotonic() + 15
        while not (self.scratch / "ready").exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        self.start_tunnel()
        self.assertEqual(self.finish(tray).split("\n"), ["shown as open", ""], "no errors expected")

    def test_there_is_only_one_icon(self):
        self.start_tunnel()
        first = self.start_tray("if ($clicked.n++ -eq 0) { [IO.File]::WriteAllText('ready', '') }")
        deadline = time.monotonic() + 15
        while not (self.scratch / "ready").exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        second = self.start_tray()
        self.finish(second, 10)
        self.assertIsNone(first.poll())

    def test_the_launcher_starts_the_icon(self):
        launcher = (ROOT / "tunnel.bat").read_text(encoding="ascii")
        self.assertIn("scripts\\tunnel-tray.ps1", launcher)


if __name__ == "__main__":
    unittest.main()
