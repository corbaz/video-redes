import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Never the port of the real tunnel. There is one icon per port, so each process
# takes its own and several can run at the same time.
PORT = 50000 + os.getpid() % 9000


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

    def write_tunnel(self, opened=True):
        (self.scratch / "home_tunnel.py").write_text(
            "import os, time\nopen('.tunnel_pid', 'w').write(str(os.getpid()))\n"
            + ("open('.tunnel_url', 'w').write('https://example.com')\n" if opened else "")
            + "time.sleep(60)\n", encoding="utf-8")

    def start_tunnel(self, opened=True):
        self.write_tunnel(opened)
        tunnel = self.start([sys.executable, "-u", "home_tunnel.py"])
        self.wait_for(self.url_file if opened else self.pid_file)
        return tunnel

    def write_launcher(self, opens=True):
        """A tunnel.bat that notes its port and, like the real one, opens the tunnel."""
        self.write_tunnel()
        run = f'"{sys.executable}" -u "%CD%\\home_tunnel.py"\n' if opens else ""
        (self.scratch / "tunnel.bat").write_text(
            f'@echo off\ncd /d "%~dp0"\n>>launched echo %PORT%\n{run}', encoding="ascii")
        self.addCleanup(self.kill_launched_tunnel)

    def kill_launched_tunnel(self):
        if self.pid_file.exists():
            subprocess.run(["taskkill", "/f", "/t", "/pid", self.pid_file.read_text()], capture_output=True)

    def wait_for(self, path, seconds=20):
        deadline = time.monotonic() + seconds
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(path.exists(), f"{path.name} never appeared")

    def start_tray(self, on_tick=""):
        # Dot-sourced, so this timer sees the tray's own $menu, $notify and $state.
        script = ("Add-Type -AssemblyName System.Windows.Forms; $clicked = @{ n = 0; on = 0; ticks = 0 }; "
                  "function Find-Choice($Text) { $menu.Items | Where-Object { $_.Text -like $Text } }; "
                  "function Get-Available { ($menu.Items | Where-Object { $_.Text -and $_.Available -and $_.Enabled } | "
                  "ForEach-Object { $_.Text.Split(' ')[0] }) -join '+' }; "
                  "$probe = New-Object System.Windows.Forms.Timer; $probe.Interval = 300; "
                  # The messages would pop up on the screen of whoever runs the tests.
                  "$mute = { function global:Show-Message($Text) { $notify.BalloonTipText = $Text } }; "
                  f"$probe.Add_Tick({{ . $mute; {on_tick} }}); $probe.Start(); "
                  f". '{self.scratch / 'scripts' / 'tunnel-tray.ps1'}' -Port {PORT}")
        return self.start(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script])

    IS_OFF = "($notify.Text -like '*nel apagado')"
    QUIT = "[System.Windows.Forms.Application]::Exit()"
    QUIT_WHEN_OFF = f"; if {IS_OFF} {{ Write-Host 'shown as off'; {QUIT} }}"
    CLICK_ON = f"; if ({IS_OFF} -and $clicked.on -lt 1) {{ $clicked.on++; (Find-Choice 'Encender*').PerformClick() }}"
    CLICK_OFF = ("$off = $menu.Items | Where-Object { $_.Text -like 'Apagar*' }; "
                 "if ($notify.Text -like '*abierto*' -and $off.Enabled -and $clicked.n -lt 1) "
                 "{ $clicked.n++; Write-Host \"icon: $($notify.Text)\"; $off.PerformClick() }")

    def finish(self, proc, seconds=30):
        try:
            return proc.communicate(timeout=seconds)[0]
        except subprocess.TimeoutExpired:
            self.fail("the process is still running")

    def test_turning_it_off_leaves_a_gray_icon_that_can_turn_it_on(self):
        tunnel = self.start_tunnel()
        # 20 ticks are 6 seconds: the icon has to stay, not just take a while to go.
        tray = self.start_tray(self.CLICK_OFF + f"; if ({self.IS_OFF} -and $clicked.ticks++ -eq 20) "
                               "{ Write-Host \"choices: $(Get-Available); gray: $([object]::ReferenceEquals($notify.Icon, $iconOff)); "
                               f"visible: $($notify.Visible)\"; {self.QUIT} }}")
        output = self.finish(tray)
        self.assertIn("icon: Video Redes: t", output)
        self.assertIn("choices: Encender+Quitar; gray: True; visible: True", output)
        self.finish(tunnel, 10)
        self.assertFalse(self.pid_file.exists() or self.url_file.exists())

    def test_the_gray_icon_turns_the_tunnel_on_again(self):
        self.start_tunnel()
        self.write_launcher()
        tray = self.start_tray(self.CLICK_OFF + self.CLICK_ON + "; if ($clicked.on -and $notify.Text -like '*abierto*') "
                               f"{{ Write-Host \"open again, choices: $(Get-Available)\"; {self.QUIT} }}")
        self.assertIn("open again, choices: Apagar", self.finish(tray))
        self.assertEqual((self.scratch / "launched").read_text().split(), [str(PORT)])

    def test_the_icon_turns_gray_when_the_tunnel_is_closed_elsewhere_and_notices_it_opening(self):
        tunnel = self.start_tunnel()
        tray = self.start_tray("if ($notify.Text -like '*abierto*') { if ($clicked.n -eq 0) { $clicked.n = 1; "
                               "[IO.File]::WriteAllText('seen', '') } elseif ($clicked.n -eq 2) "
                               f"{{ Write-Host 'open again'; {self.QUIT} }} }}; "
                               f"if ({self.IS_OFF} -and $clicked.n -eq 1) {{ $clicked.n = 2; "
                               "Write-Host \"choices: $(Get-Available)\"; [IO.File]::WriteAllText('gray', '') }")
        self.wait_for(self.scratch / "seen")
        self.kill(tunnel)
        self.wait_for(self.scratch / "gray")
        self.start_tunnel()
        output = self.finish(tray, 20)
        self.assertIn("choices: Encender+Quitar", output)
        self.assertIn("open again", output)

    def test_turning_it_on_first_closes_the_app_left_behind(self):
        tunnel = self.start_tunnel()
        (self.scratch / "src").mkdir()
        server = self.scratch / "src" / "server.py"
        server.write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
        app = self.start([sys.executable, str(server)])
        self.write_launcher()
        tray = self.start_tray("if ($notify.Text -like '*abierto*' -and -not $clicked.on) { [IO.File]::WriteAllText('seen', '') }; "
                               f"if ({self.IS_OFF} -and (Test-Path 'click')) {{ (Find-Choice 'Encender*').PerformClick() }}; "
                               f"if ((Test-Path 'launched') -and $notify.Text -like '*abierto*') {{ {self.QUIT} }}")
        self.wait_for(self.scratch / "seen")
        self.kill(tunnel)
        time.sleep(2)
        self.assertIsNone(app.poll(), "closing only the tunnel must not close the app")
        (self.scratch / "click").touch()
        self.finish(tray)
        self.assertIsNotNone(app.poll(), "a second copy of the app would stay open")

    def test_turning_it_on_warns_about_something_that_could_not_be_closed(self):
        tunnel = self.start_tunnel()
        self.write_launcher()
        (self.scratch / "scripts" / "stop-tunnel.ps1").write_text("param($Port)\nexit 1\n", encoding="ascii")
        tray = self.start_tray("if ($notify.Text -like '*abierto*' -and -not $clicked.on) { [IO.File]::WriteAllText('seen', '') }"
                               + self.CLICK_ON + "; if ($clicked.on -and $notify.Text -like '*abierto*') "
                               f"{{ Write-Host \"open, message: $($notify.BalloonTipText)\"; {self.QUIT} }}")
        self.wait_for(self.scratch / "seen")
        self.kill(tunnel)
        self.assertRegex(self.finish(tray), "open, message: No se pudo cerrar")

    def test_a_tunnel_that_does_not_open_can_be_turned_on_again(self):
        self.start_tunnel()
        self.write_launcher(opens=False)
        # The wait is a minute long: once the launcher ran, bring its end forward.
        tray = self.start_tray(self.CLICK_OFF + self.CLICK_ON + "; if ((Test-Path 'launched') -and $clicked.ticks++ -eq 5) "
                               "{ Write-Host \"opening, choices: $(Get-Available).\"; $state.deadline = (Get-Date).AddSeconds(-1) }; "
                               f"if ($clicked.ticks -gt 6 -and {self.IS_OFF}) {{ Write-Host \"then: $(Get-Available)\"; {self.QUIT} }}")
        output = self.finish(tray)
        self.assertIn("opening, choices: .", output)
        self.assertIn("then: Encender+Quitar", output)

    def test_the_gray_icon_can_be_removed(self):
        self.start_tunnel()
        tray = self.start_tray(self.CLICK_OFF + f"; if {self.IS_OFF} {{ $quit = Find-Choice 'Quitar*'; "
                               "Write-Host \"found: $($quit.Available)\"; $quit.PerformClick() }")
        self.assertIn("found: True", self.finish(tray))
        self.assertEqual(tray.returncode, 0)

    def test_another_program_that_got_the_old_pid_is_not_the_tunnel(self):
        other = self.start([sys.executable, "-c", "import time; time.sleep(60)"])
        self.pid_file.write_text(str(other.pid), encoding="utf-8")
        os.utime(self.pid_file, (time.time() - 3600,) * 2)
        tray = self.start_tray("$state.deadline = (Get-Date).AddSeconds(-1)" + self.QUIT_WHEN_OFF)
        self.assertIn("shown as off", self.finish(tray, 15))

    def test_a_failed_shutdown_keeps_the_icon_and_can_be_retried(self):
        self.start_tunnel()
        stop = self.scratch / "scripts" / "stop-tunnel.ps1"
        stop.write_text("param($Port)\nAdd-Content \"$PSScriptRoot\\calls\" x\n"
                        "if ((Get-Content \"$PSScriptRoot\\calls\").Count -lt 2) { exit 1 }\nexit 0\n", encoding="ascii")
        tray = self.start_tray(
            "$off = $menu.Items | Where-Object { $_.Text -like 'Apagar*' }; "
            "if ($clicked.n -eq 1 -and $off.Enabled) { Write-Host \"after failing: $($notify.Text)\" }; "
            "if ($clicked.n -lt 2 -and $off.Enabled -and $notify.Text -notlike '*Abriendo*') "
            "{ $clicked.n++; $off.PerformClick() }" + self.QUIT_WHEN_OFF)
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
        # Its exit code says nothing: the parent may end by itself once its child is gone.
        subprocess.run(["taskkill", "/f", "/t", "/pid", str(proc.pid)], capture_output=True)
        proc.wait(10)

    def test_after_a_failed_shutdown_the_icon_still_notices_the_tunnel_closing(self):
        tunnel = self.start_tunnel()
        tray = self.fail_to_stop(self.QUIT_WHEN_OFF.lstrip("; "))
        (self.scratch / "stuck").unlink()
        self.kill(tunnel)
        self.assertIn("shown as off", self.finish(tray, 20))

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
        self.assertRegex(launcher, r"(?m)^echo .*tunnel-off\.bat", "the way out when the icon is not visible")


if __name__ == "__main__":
    unittest.main()
