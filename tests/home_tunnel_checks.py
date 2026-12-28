import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from home_link_checks import SECRET, THREADS, PublicSiteCase, home_link, server

HOME_TUNNEL = Path(__file__).resolve().parents[1] / "home_tunnel.py"
sys.path.insert(0, str(HOME_TUNNEL.parent))

import tunnel_status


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


class HomePcTests(PublicSiteCase):
    """The program that runs at home, as tunnel.bat starts it, against the real public server."""

    def setUp(self):
        super().setUp()
        polls = mock.patch.object(home_link, "POLL_SECONDS", 2)
        polls.start()
        self.addCleanup(polls.stop)
        self.scratch = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.scratch, ignore_errors=True)
        shutil.copy(HOME_TUNNEL, self.scratch)
        self.open_mark = self.scratch / ".tunnel_url"
        self.asked = []
        self.local_answer = lambda url: {"success": True, "title": f"casa: {url}"}
        self.local_app = self.open_local_app()

    def open_local_app(self, port=0):
        case = self

        class LocalApp(BaseHTTPRequestHandler):
            def do_POST(self):
                url = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["url"]
                case.asked.append((self.path, url, self.headers.get("X-No-Forward")))
                body = json.dumps(case.local_answer(url)).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        app = ThreadingHTTPServer(("127.0.0.1", port), LocalApp)
        threading.Thread(target=app.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(self.close_site, app)
        return app

    def start(self, secret=SECRET):
        env = {**os.environ, "ADMIN_SECRET": secret, "PORT": str(self.local_app.server_port),
               "RAILWAY_URL": self.address + "/", "PYTHONIOENCODING": "utf-8"}
        self.log = self.scratch / "log"
        with self.log.open("wb") as log:
            proc = subprocess.Popen([sys.executable, "-u", str(self.scratch / "home_tunnel.py")], env=env,
                                    stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        self.addCleanup(self.stop, proc)
        return proc

    @staticmethod
    def stop(proc):
        if sys.platform == "win32":  # the interpreter of a virtual environment is a child process
            subprocess.run(["taskkill", "/f", "/t", "/pid", str(proc.pid)], capture_output=True)
        proc.kill()
        proc.wait(10)

    def is_open(self):
        return self.open_mark.exists() and bool(self.open_mark.read_text(encoding="utf-8"))

    def wait_for(self, condition, what, seconds=15):
        deadline = time.monotonic() + seconds
        while not condition():
            if time.monotonic() > deadline:
                self.fail(f"{what}. Output:\n{self.log.read_text(encoding='utf-8')}")
            time.sleep(0.05)

    def text(self):
        return self.log.read_text(encoding="utf-8")

    def test_a_link_is_solved_at_home_as_soon_as_it_starts(self):
        started = time.monotonic()
        self.start()
        self.wait_for(self.is_open, "never shown as open")
        self.assertLess(time.monotonic() - started, 8)
        self.assertEqual(self.visit()["title"], f"casa: {THREADS}")
        self.assertEqual(self.asked, [("/api/extract", THREADS, "1")])
        self.assertIn("[OK]", self.text())

    def test_it_stays_connected_while_a_slow_link_is_being_solved(self):
        # Longer than the time after which a silent home PC counts as off.
        def slow(url):
            time.sleep(3 if url.endswith("lento") else 0)
            return {"success": True, "title": url}

        self.local_answer = slow
        self.start()
        self.wait_for(self.is_open, "never shown as open")
        with ThreadPoolExecutor(1) as pool:
            slow_visitor = pool.submit(self.visit, THREADS + "lento")
            time.sleep(0.3)
            started = time.monotonic()
            self.assertEqual(self.visit(THREADS + "otro")["title"], THREADS + "otro")
            self.assertLess(time.monotonic() - started, 2, "one link must not wait for another")
            self.assertEqual(slow_visitor.result(15)["title"], THREADS + "lento")

    def test_it_comes_back_by_itself_when_the_site_restarts(self):
        self.start()
        self.wait_for(self.is_open, "never shown as open")
        port = self.site.server_port
        self.close_site(self.site)
        server.home_link = home_link.HomeLink()  # everything was in memory
        self.wait_for(lambda: not self.is_open(), "still shown as open without the site", 40)
        self.open_site(port)
        self.wait_for(self.is_open, "did not connect again")
        self.assertTrue(self.visit()["success"])

    def test_a_link_right_after_turning_off_and_on_is_solved(self):
        first = self.start()
        self.wait_for(self.is_open, "never shown as open")
        time.sleep(0.5)  # let it wait for links
        self.stop(first)
        self.open_mark.write_text("", encoding="utf-8")  # as stop-tunnel.ps1 leaves it
        self.start()
        self.wait_for(self.is_open, "never shown as open again")
        started = time.monotonic()
        self.assertTrue(self.visit()["success"])
        self.assertLess(time.monotonic() - started, 6)

    def test_a_link_cannot_send_codes_to_the_window(self):
        self.start()
        self.wait_for(self.is_open, "never shown as open")
        self.assertTrue(self.visit(THREADS + "\x1b]0;otro\x07")["success"])
        self.assertIn("Resolviendo", self.text())
        self.assertNotIn("\x1b", self.text())

    def test_it_is_not_open_while_the_local_app_is_down(self):
        port = self.local_app.server_port
        self.close_site(self.local_app)
        self.start()
        self.wait_for(lambda: "app local" in self.text(), "no reason was given")
        self.assertFalse(self.is_open())
        self.assertTrue(self.visit()["server_off"])
        self.open_local_app(port)
        self.wait_for(self.is_open, "did not notice the local app")

    def test_an_app_that_fails_with_one_link_does_not_stop_the_rest(self):
        self.local_answer = lambda url: {"success": True} if url.endswith("bien") else 1 / 0
        self.start()
        self.wait_for(self.is_open, "never shown as open")
        with mock.patch.object(ThreadingHTTPServer, "handle_error"):
            self.assertTrue(self.visit(THREADS + "mal")["server_off"])
        self.assertTrue(self.visit(THREADS + "bien")["success"])

    def test_an_unexpected_answer_from_the_site_does_not_stop_it(self):
        shapes = [[], {"job": {"url": "u"}}, {"job": [1]}, {"job": {"id": "1"}}]
        original = server.VideoDownloaderHandler.handle_home_next

        def answer(handler):
            if shapes:
                handler._read_home_request()
                handler.send_json_response(shapes.pop(0))
            else:
                original(handler)

        with mock.patch.object(server.VideoDownloaderHandler, "handle_home_next", answer):
            self.start()
            self.wait_for(self.is_open, "did not recover", 25)
            self.assertTrue(self.visit()["success"])
        self.assertEqual(self.text().count("[!]"), 1)

    def test_an_answer_the_site_rejects_is_explained_and_not_solved_again(self):
        self.local_answer = lambda url: ["not an object"] if url.endswith("lista") else {"title": "a" * 5000}
        self.start()
        self.wait_for(self.is_open, "never shown as open")
        with mock.patch.object(server, "HOME_REQUEST_MAX_BYTES", 2000):
            for url in (THREADS + "lista", THREADS + "enorme"):
                with self.subTest(url=url):
                    self.asked.clear()
                    self.assertTrue(self.visit(url)["server_off"])
                    self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.text().count("[X]"), 2)

    def test_the_open_mark_of_a_previous_run_is_cleared(self):
        self.open_mark.write_text("https://example.com", encoding="utf-8")
        self.close_site(self.local_app)
        self.start()
        self.wait_for(lambda: not self.is_open(), "still shown as open")

    def test_the_open_mark_is_kept_up_to_date(self):
        # tunnel-status.bat only trusts a recent one, and another copy can clear it.
        self.start()
        self.wait_for(self.is_open, "never shown as open")
        self.open_mark.write_text("", encoding="utf-8")
        self.wait_for(self.is_open, "the mark was not written again", 6)

    def test_a_wrong_secret_is_explained_and_never_printed(self):
        proc = self.start(secret="equivocada-123")
        self.wait_for(lambda: "ADMIN_SECRET" in self.text(), "the reason was not given")
        self.assertFalse(self.is_open())
        self.assertIsNone(proc.poll(), "the window would close before anyone could read it")
        self.assertNotIn("equivocada-123", self.text())

    def test_the_reason_is_not_repeated_on_every_attempt(self):
        self.close_site(self.site)
        self.start()
        self.wait_for(lambda: "[!]" in self.text(), "no reason was given")
        time.sleep(7)
        self.assertEqual(self.text().count("[!]"), 1)


class TunnelStatusTests(unittest.TestCase):
    def test_only_a_recent_mark_counts_as_connected(self):
        mark = Path(tempfile.mkdtemp()) / ".tunnel_url"
        self.addCleanup(shutil.rmtree, mark.parent, ignore_errors=True)
        with mock.patch.object(tunnel_status, "_URL_FILE", str(mark)):
            self.assertFalse(tunnel_status._connected())
            mark.write_text("", encoding="utf-8")
            self.assertFalse(tunnel_status._connected())
            mark.write_text("https://example.com", encoding="utf-8")
            self.assertTrue(tunnel_status._connected())
            old = time.time() - 120  # the program was killed: nobody cleared the mark
            os.utime(mark, (old, old))
            self.assertFalse(tunnel_status._connected())


if __name__ == "__main__":
    unittest.main()
