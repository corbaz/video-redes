import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "stop-tunnel.ps1"
# A port the real tunnel never uses, so these checks cannot touch it.
PORT = 59321


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class StopTunnelTests(unittest.TestCase):
    """Runs stop-tunnel.ps1 against decoy processes started by the test."""

    def setUp(self):
        self.scratch = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.scratch, ignore_errors=True)
        self.pid_file = self.scratch / ".tunnel_pid"

    def start(self, args):
        proc = subprocess.Popen(args, cwd=self.scratch, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(proc.wait, 10)
        self.addCleanup(subprocess.run, ["taskkill", "/f", "/t", "/pid", str(proc.pid)], capture_output=True)
        return proc

    def start_python(self, name):
        (self.scratch / name).write_text("import time\ntime.sleep(60)\n", encoding="utf-8")
        return self.start([sys.executable, "-u", name])

    def start_cloudflared(self, port):
        # cmd.exe under another name: it only has to look like cloudflared.
        exe = self.scratch / "cloudflared.exe"
        if not exe.exists():
            shutil.copy(os.environ["COMSPEC"], exe)
        return self.start(f'"{exe}" /c ping -n 60 127.0.0.1 & rem tunnel --url http://localhost:{port}')

    def stop(self):
        result = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT),
             "-PidFile", str(self.pid_file), "-Port", str(PORT)],
            capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def assert_stopped(self, proc):
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            self.fail("the process is still running")

    def test_the_saved_tunnel_process_is_stopped(self):
        tunnel = self.start_python("home_tunnel.py")
        self.pid_file.write_text(str(tunnel.pid), encoding="utf-8")
        self.stop()
        self.assert_stopped(tunnel)

    def test_a_reused_pid_of_another_program_is_left_alone(self):
        other = self.start_python("other_program.py")
        self.pid_file.write_text(str(other.pid), encoding="utf-8")
        self.stop()
        self.assertIsNone(other.poll())

    def test_only_this_projects_cloudflared_is_stopped(self):
        ours, longer_port, other = (self.start_cloudflared(p) for p in (PORT, f"{PORT}0", 3000))
        self.stop()
        self.assert_stopped(ours)
        self.assertIsNone(longer_port.poll())
        self.assertIsNone(other.poll())

    def test_a_missing_or_corrupt_pid_file_is_ignored(self):
        self.stop()
        for content in ("", "not a pid", "0"):
            with self.subTest(content=content):
                self.pid_file.write_text(content, encoding="utf-8")
                self.stop()

    def stop_with_stubs(self, stubs):
        # PowerShell functions win over cmdlets and programs with the same name.
        return subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
             f"{stubs}; & '{SCRIPT}' -PidFile '{self.pid_file}' -Port {PORT}; exit $LASTEXITCODE"],
            capture_output=True, text=True, timeout=60, check=False).returncode

    def test_a_tunnel_that_could_not_be_stopped_is_reported(self):
        tunnel = self.start_python("home_tunnel.py")
        self.pid_file.write_text(str(tunnel.pid), encoding="utf-8")
        self.assertEqual(self.stop_with_stubs("function taskkill {}"), 1)
        self.assertIsNone(tunnel.poll())
        self.assertEqual(self.stop_with_stubs("function Get-CimInstance { throw 'query failed' }"), 1)

    def test_a_process_that_cannot_be_inspected_is_reported(self):
        # An elevated process hides its command line from a normal user. Services
        # (session 0) hide it too, but the tunnel never runs as a service.
        self.pid_file.write_text("4321", encoding="utf-8")
        stub = ("function Get-CimInstance {{ if ($args -match '{query}') {{ [pscustomobject]@{{ ProcessId = 4321; "
                "Name = '{name}'; SessionId = {session}; CommandLine = $null }} }} }}; function taskkill {{}}")
        for query, name, session, code in (
            ("ProcessId", "python.exe", 1, 1),
            ("ProcessId", "python.exe", 0, 0),
            ("ProcessId", "notepad.exe", 1, 0),
            ("cloudflared", "cloudflared.exe", 1, 1),
            ("cloudflared", "cloudflared.exe", 0, 0),
        ):
            with self.subTest(name=name, session=session):
                self.assertEqual(self.stop_with_stubs(stub.format(query=query, name=name, session=session)), code)

    def batch_copy(self):
        """tunnel-off.bat pointing to the scratch folder and to window titles nobody uses."""
        (self.scratch / "scripts").mkdir()
        shutil.copy(SCRIPT, self.scratch / "scripts")
        batch = (SCRIPT.parents[1] / "tunnel-off.bat").read_text(encoding="ascii")
        self.assertIn("cd /d c:\\www\\video-redes", batch)
        batch = batch.replace("c:\\www\\video-redes", f'"{self.scratch}"').replace("Video-Redes ", "Stop-Tunnel-Test ")
        copy = self.scratch / "tunnel-off.bat"
        copy.write_text(batch, encoding="mbcs")
        return copy

    def test_the_batch_file_warns_and_keeps_the_state_when_the_tunnel_survives(self):
        copy = self.batch_copy()
        (self.scratch / "scripts" / SCRIPT.name).write_text("exit 1\n", encoding="ascii")
        url_file = self.scratch / ".tunnel_url"
        for file in (self.pid_file, url_file):
            file.write_text("1", encoding="utf-8")
        output = subprocess.run(["cmd", "/c", str(copy)], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                env={**os.environ, "PORT": str(PORT)}, timeout=60, check=False).stdout
        self.assertIn("ATENCION", output)
        self.assertNotIn("Listo", output)
        self.assertTrue(self.pid_file.exists() and url_file.exists())

    def test_the_batch_file_finishes_even_if_powershell_is_a_wrapper(self):
        # A powershell.cmd earlier in PATH never returns control to the caller.
        shims = self.scratch / "bin"
        shims.mkdir()
        (shims / "powershell.cmd").write_text("@echo off\n", encoding="ascii")
        copy = self.batch_copy()
        tunnel = self.start_python("home_tunnel.py")
        self.pid_file.write_text(str(tunnel.pid), encoding="utf-8")
        url_file = self.scratch / ".tunnel_url"
        url_file.write_text("https://example.com", encoding="utf-8")
        env = {**os.environ, "PORT": str(PORT), "PATH": f"{shims};{os.environ['PATH']}"}
        subprocess.run(["cmd", "/c", str(copy)], stdin=subprocess.DEVNULL, capture_output=True, env=env,
                       timeout=60, check=False)

        self.assert_stopped(tunnel)
        self.assertFalse(self.pid_file.exists())
        self.assertFalse(url_file.exists())


if __name__ == "__main__":
    unittest.main()
