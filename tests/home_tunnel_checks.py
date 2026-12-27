import importlib.util
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HOME_TUNNEL = Path(__file__).resolve().parents[1] / "home_tunnel.py"


class HomeTunnelSecretTests(unittest.TestCase):
    """home_tunnel.py reads ADMIN_SECRET from the .env next to it."""

    def load(self, dotenv=None, environ=None):
        # Import a copy from a scratch directory so the real .env is never read.
        scratch = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, scratch, ignore_errors=True)
        script = Path(shutil.copy(HOME_TUNNEL, scratch))
        if dotenv is not None:
            (scratch / ".env").write_text(dotenv, encoding="utf-8")

        clean = {k: v for k, v in os.environ.items() if k not in ("ADMIN_SECRET", "PORT")}
        clean.update(environ or {})
        with mock.patch.dict(os.environ, clean, clear=True):
            spec = importlib.util.spec_from_file_location("home_tunnel_copy", script)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        return module

    def test_secret_is_read_from_dotenv(self):
        self.assertEqual(self.load("ADMIN_SECRET=from-file\n").ADMIN_SECRET, "from-file")

    def test_environment_wins_over_dotenv(self):
        module = self.load("ADMIN_SECRET=from-file\n", {"ADMIN_SECRET": "from-env"})
        self.assertEqual(module.ADMIN_SECRET, "from-env")

    def test_without_dotenv_the_secret_stays_empty_so_it_is_prompted(self):
        self.assertEqual(self.load().ADMIN_SECRET, "")

    def test_blank_dotenv_value_stays_empty_so_it_is_prompted(self):
        self.assertEqual(self.load("ADMIN_SECRET=\n").ADMIN_SECRET, "")

    def test_the_pid_is_saved_before_asking_for_the_secret(self):
        # tunnel-off.bat and the tray icon find the process by its saved PID.
        module = self.load()
        saved = []

        def prompt(_text):
            saved.append(Path(module._PID_FILE).read_text(encoding="utf-8"))
            raise KeyboardInterrupt

        with mock.patch("builtins.input", prompt), self.assertRaises(KeyboardInterrupt):
            module.main()
        self.assertEqual(saved, [str(os.getpid())])


if __name__ == "__main__":
    unittest.main()
