import importlib.util
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HOME_TUNNEL = Path(__file__).resolve().parents[1] / "home_tunnel.py"


class HomeTunnelCase(unittest.TestCase):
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


class HomeTunnelSecretTests(HomeTunnelCase):
    """home_tunnel.py reads ADMIN_SECRET from the .env next to it."""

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


class FakeCloudflared:
    """Prints its address like the real one and stays open until it is stopped or `dies_at`."""

    def __init__(self, world):
        self.world, self.opened_at, self.stopped = world, world.now, False
        self.url = f"https://name-{len(world.launched)}.trycloudflare.com"
        has_address = len(world.launched) not in world.without_address
        self.stdout = [f"INF |  {self.url}  |\n"] if has_address else ["ERR failed to request quick Tunnel\n"]
        world.launched.append(self)

    def poll(self):
        died = self.world.dies_after is not None and self.world.now - self.opened_at >= self.world.dies_after
        return 1 if self.stopped or died else None

    def terminate(self):
        self.stopped = True


class HomeTunnelPublishTests(HomeTunnelCase):
    """Cloudflare may take minutes to publish the name of a new tunnel. Time is simulated."""

    def run_main(self, answers, seconds, dies_after=None, without_address=()):
        """Runs main() for some simulated seconds. answers(proc, age): whether that address answers."""
        module = self.load("ADMIN_SECRET=x\n")
        world = self
        self.now, self.launched, self.dies_after = 0.0, [], dies_after
        self.without_address = without_address
        self.registered, self.url_file_log = [], []
        url_file = Path(module._URL_FILE)

        class Clock:
            @staticmethod
            def monotonic():
                return world.now

            @staticmethod
            def sleep(length):
                world.now += length
                world.url_file_log.append((world.now, url_file.read_text(encoding="utf-8") if url_file.exists() else None))
                if world.now >= seconds:
                    raise KeyboardInterrupt

        class InlineThread:
            def __init__(self, target, args=(), daemon=None):
                self.run = lambda: target(*args)

            def start(self):
                self.run()

        def get(url, timeout=None):
            proc = next(p for p in self.launched if p.url == url)
            if proc.stopped or not answers(proc, self.now - proc.opened_at):
                raise module.requests.ConnectionError("the name does not exist")

        def post(url, json=None, timeout=None):
            self.registered.append((self.now, json["url"]))
            return mock.Mock(status_code=200, json=lambda: {"success": True})

        with mock.patch.object(module, "time", Clock), mock.patch.object(module.threading, "Thread", InlineThread), \
                mock.patch.object(module.subprocess, "Popen", lambda *a, **k: FakeCloudflared(self)), \
                mock.patch.object(module, "_find_cloudflared", lambda: "cloudflared"), \
                mock.patch.object(module.requests, "get", get), mock.patch.object(module.requests, "post", post), \
                mock.patch("builtins.print"):
            module.main()
        self.assertTrue(self.launched[-1].stopped, "cloudflared was left running")
        self.assertFalse(Path(module._PID_FILE).exists())
        self.assertFalse(url_file.exists() and url_file.read_text(encoding="utf-8"))
        return module

    def test_a_name_that_takes_minutes_keeps_the_same_tunnel(self):
        self.run_main(lambda proc, age: age >= 14 * 60, 16 * 60)
        self.assertEqual(len(self.launched), 1)

    def test_the_address_is_announced_only_once_it_answers(self):
        self.run_main(lambda proc, age: age >= 300, 400)
        self.assertGreaterEqual(self.registered[0][0], 300)
        self.assertLess(self.registered[0][0], 330)
        self.assertEqual({text or "" for now, text in self.url_file_log if now < 300}, {""})
        self.assertEqual(self.url_file_log[-1][1], self.launched[0].url)

    def test_a_tunnel_that_stops_answering_is_replaced(self):
        self.run_main(lambda proc, age: proc is not self.launched[0] or age < 100, 400)
        self.assertEqual(len(self.launched), 2)
        self.assertLess(self.launched[1].opened_at, 200)
        self.assertTrue(self.launched[0].stopped)
        self.assertEqual(self.registered[-1][1], self.launched[1].url)

    def test_one_missed_check_does_not_replace_the_tunnel(self):
        self.run_main(lambda proc, age: not 100 <= age < 130, 400)
        self.assertEqual(len(self.launched), 1)

    def test_a_name_that_is_never_published_is_replaced_in_the_end(self):
        self.run_main(lambda proc, age: proc is not self.launched[0], 40 * 60)
        self.assertEqual(len(self.launched), 2)
        self.assertGreater(self.launched[1].opened_at, 15 * 60)

    def test_cloudflared_closing_while_waiting_is_noticed(self):
        self.run_main(lambda proc, age: False, 130, dies_after=60)
        self.assertEqual(len(self.launched), 2)
        self.assertEqual(self.registered, [])

    def test_cloudflared_closing_again_and_again_does_not_ask_for_addresses_nonstop(self):
        self.run_main(lambda proc, age: False, 300, dies_after=1)
        self.assertGreater(len(self.launched), 3)
        self.assertLessEqual(len(self.launched), 300 / 30 + 1)

    def test_it_recovers_when_no_address_is_given(self):
        # Offline, or Cloudflare rejects the request.
        self.run_main(lambda proc, age: proc is not self.launched[0] or age < 100, 700, without_address=(1, 2))
        self.assertEqual(len(self.launched), 4)
        self.assertEqual(self.registered[-1][1], self.launched[3].url)
        gaps = [b.opened_at - a.opened_at for a, b in zip(self.launched[1:], self.launched[2:])]
        self.assertGreaterEqual(min(gaps), 30)


if __name__ == "__main__":
    unittest.main()
