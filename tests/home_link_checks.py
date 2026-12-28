import json
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import server
from common import home_link

SECRET = "clave-de-prueba-ñ"
THREADS = "https://www.threads.com/@someone/post/abc"


class PublicSiteCase(unittest.TestCase):
    """The real server, like the public one: it cannot extract these links by itself."""

    def setUp(self):
        for patch in (
            mock.patch.object(server, "ADMIN_SECRET", SECRET),
            mock.patch.object(server, "home_link", home_link.HomeLink()),
            mock.patch.object(server, "expand_short_link", lambda url: url),
            mock.patch.object(server.VideoDownloaderHandler, "extract_video_info",
                              lambda _self, _url: {"success": False, "needs_remote": True, "error": "needs a browser"}),
            mock.patch.object(home_link, "GRACE_SECONDS", 1),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        for logger in (server.logger, home_link.logger):
            logger.disabled = True
            self.addCleanup(setattr, logger, "disabled", False)
        self.site = self.open_site()

    def open_site(self, port=0):
        site = server.ThreadedHTTPServer(("127.0.0.1", port), server.VideoDownloaderHandler)
        threading.Thread(target=site.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(self.close_site, site)
        self.address = f"http://127.0.0.1:{site.server_port}"
        return site

    @staticmethod
    def close_site(site):
        site.shutdown()
        site.server_close()

    def post(self, path, data, **options):
        return requests.post(self.address + path, json=data, timeout=30, **options)

    def visit(self, url=THREADS, **options):
        """What the page asks when somebody pastes a link."""
        return self.post("/api/extract", {"url": url}, **options).json()


class HomeLinkTests(PublicSiteCase):
    def next_job(self, wait=5, secret=SECRET, working=()):
        return self.post("/api/home/next", {"secret": secret, "wait": wait, "working": list(working)})

    def answer(self, job, result, secret=SECRET):
        return self.post("/api/home/result", {"secret": secret, "id": job["id"], "result": result})

    def visit_in_background(self, *args, **options):
        pool = ThreadPoolExecutor(1)
        self.addCleanup(pool.shutdown)
        return pool.submit(self.visit, *args, **options)

    def test_without_the_home_pc_the_visitor_is_told_at_once(self):
        started = time.monotonic()
        self.assertTrue(self.visit()["server_off"])
        self.assertLess(time.monotonic() - started, 1)

    def test_the_home_pc_gets_the_link_and_the_visitor_its_answer(self):
        self.next_job(wait=0)
        visitor = self.visit_in_background()
        job = self.next_job().json()["job"]
        self.assertEqual(job["url"], THREADS)
        self.assertTrue(self.answer(job, {"success": True, "title": "Título"}).json()["success"])
        self.assertEqual(visitor.result(10), {"success": True, "title": "Título"})

    def test_an_error_from_the_home_pc_reaches_the_visitor(self):
        self.next_job(wait=0)
        visitor = self.visit_in_background()
        self.answer(self.next_job().json()["job"], {"success": False, "error": "La historia venció"})
        result = visitor.result(10)
        self.assertEqual(result["error"], "La historia venció")
        self.assertNotIn("server_off", result)

    def test_a_home_pc_that_could_not_answer_counts_as_off(self):
        self.next_job(wait=0)
        visitor = self.visit_in_background()
        self.answer(self.next_job().json()["job"], None)
        self.assertTrue(visitor.result(10)["server_off"])

    def test_an_answer_that_is_not_an_object_is_rejected(self):
        self.next_job(wait=0)
        visitor = self.visit_in_background()
        job = self.next_job().json()["job"]
        self.assertEqual(self.answer(job, "hola").status_code, 400)
        self.answer(job, {"success": True})
        self.assertTrue(visitor.result(10)["success"])

    def test_each_visitor_gets_the_answer_to_its_own_link(self):
        self.next_job(wait=0)
        urls = [f"{THREADS}{n}" for n in range(6)]
        with ThreadPoolExecutor(12) as pool:
            visitors = [pool.submit(self.visit, url) for url in urls]
            jobs = []
            for _ in urls:
                jobs.append(self.next_job(working=[job["id"] for job in jobs]).json()["job"])
            self.assertEqual({job["url"] for job in jobs}, set(urls))
            for job in reversed(jobs):
                self.answer(job, {"success": True, "title": job["url"]})
            self.assertEqual([visitor.result(10)["title"] for visitor in visitors], urls)

    def test_only_the_secret_gives_access(self):
        for secret in ("otra", "", None, 5, "clave-de-prueba-n", "\ud800"):
            with self.subTest(secret=secret):
                self.assertEqual(self.next_job(wait=0, secret=secret).status_code, 403)
                self.assertEqual(self.answer({"id": "x"}, {}, secret=secret).status_code, 403)
        self.assertTrue(self.visit()["server_off"], "a rejected request must not count as the home PC")

    def test_without_a_secret_configured_nobody_has_access(self):
        with mock.patch.object(server, "ADMIN_SECRET", ""):
            self.assertEqual(self.next_job(wait=0, secret="").status_code, 403)

    def test_a_stranger_cannot_answer_a_pending_link(self):
        self.next_job(wait=0)
        visitor = self.visit_in_background()
        job = self.next_job().json()["job"]
        self.assertEqual(self.answer(job, {"success": True, "title": "falso"}, secret="otra").status_code, 403)
        self.answer(job, {"success": True, "title": "bueno"})
        self.assertEqual(visitor.result(10)["title"], "bueno")

    def test_malformed_and_oversized_requests_are_rejected(self):
        url = self.address + "/api/home/next"
        for body in (b"no es json", b"[]", b'"x"', b"[" * 100000):
            self.assertEqual(requests.post(url, data=body, timeout=10).status_code, 400)
        for length in ("x", "-1", ""):
            with self.subTest(length=length):  # requests would correct it
                connection = HTTPConnection("127.0.0.1", self.site.server_port, timeout=10)
                self.addCleanup(connection.close)
                connection.request("POST", "/api/home/next", headers={"Content-Length": length})
                self.assertEqual(connection.getresponse().status, 400)
        huge = json.dumps({"secret": SECRET, "x": "a" * (server.HOME_REQUEST_MAX_BYTES + 1)}).encode()
        try:
            self.assertEqual(requests.post(url, data=huge, timeout=10).status_code, 413)
        except requests.ConnectionError:
            pass  # closed without reading it: also a rejection

    def test_the_wait_has_a_limit(self):
        with mock.patch.object(home_link, "POLL_SECONDS", 0.3):
            for wait in (9999, "x", None, -5):
                with self.subTest(wait=wait):
                    started = time.monotonic()
                    self.assertIsNone(self.next_job(wait=wait).json()["job"])
                    self.assertLess(time.monotonic() - started, 2)

    def test_a_home_pc_that_goes_away_with_a_link_does_not_leave_the_visitor_waiting(self):
        self.next_job(wait=0)
        visitor = self.visit_in_background()
        self.assertTrue(self.next_job().json()["job"])
        started = time.monotonic()
        self.assertTrue(visitor.result(10)["server_off"])
        self.assertLess(time.monotonic() - started, 4)

    def test_a_link_lost_on_the_way_is_handed_out_again(self):
        # Turning off and on at once: the site gives the link to the connection that died.
        self.next_job(wait=0)
        visitor = self.visit_in_background()
        lost = self.next_job().json()["job"]
        again = self.next_job(wait=0).json()["job"]
        self.assertEqual(again, lost)
        self.answer(again, {"success": True})
        self.assertTrue(visitor.result(10)["success"])

    def test_a_link_being_solved_is_not_handed_out_again(self):
        self.next_job(wait=0)
        visitor = self.visit_in_background()
        job = self.next_job().json()["job"]
        self.assertIsNone(self.next_job(wait=0, working=[job["id"]]).json()["job"])
        self.answer(job, {"success": True})
        self.assertTrue(visitor.result(10)["success"])

    def test_a_malformed_list_of_links_being_solved_is_harmless(self):
        for working in (None, 5, "x", [None, {}, [1]]):
            with self.subTest(working=working):
                answer = self.post("/api/home/next", {"secret": SECRET, "wait": 0, "working": working})
                self.assertEqual((answer.status_code, answer.json()["job"]), (200, None))

    def test_a_link_with_broken_text_does_not_block_the_rest(self):
        # Half of an emoji: valid in JSON, impossible to encode.
        self.next_job(wait=0)
        broken = self.visit_in_background(THREADS + "\ud800")
        job = self.next_job()
        self.assertEqual(job.status_code, 200)
        self.answer(job.json()["job"], {"success": False, "error": "no existe \ud800"})
        self.assertIn("no existe", broken.result(10)["error"])

    def test_the_log_says_why_a_link_was_not_solved(self):
        def reason(answer=None):
            home_link.logger.disabled = False
            with self.assertLogs(home_link.logger) as logs:
                visitor = self.visit_in_background()
                if answer:
                    answer(self.next_job().json()["job"])
                visitor.result(10)
            return logs.output[-1]

        self.assertIn("no está conectada", reason())
        self.next_job(wait=0)
        self.assertIn("no pudo", reason(lambda job: self.answer(job, None)))
        self.assertIn("resuelto", reason(lambda job: self.answer(job, {"success": True})))
        self.assertIn("se desconectó", reason(lambda job: None))
        self.next_job(wait=0)
        with mock.patch.object(home_link, "GRACE_SECONDS", 60), mock.patch.object(home_link, "SOLVE_SECONDS", 1):
            self.assertIn("tardó", reason(lambda job: None))

    def test_a_late_answer_is_ignored(self):
        self.next_job(wait=0)
        visitor = self.visit_in_background()
        job = self.next_job().json()["job"]
        visitor.result(10)
        self.assertFalse(self.answer(job, {"success": True}).json()["success"])

    def test_a_link_nobody_waits_for_anymore_is_not_handed_out(self):
        self.next_job(wait=0)
        self.assertTrue(self.visit()["server_off"])  # the home PC never came back for it
        self.assertIsNone(self.next_job(wait=0).json()["job"])

    def test_the_home_pc_never_sends_a_link_back(self):
        self.next_job(wait=0)
        self.assertNotIn("server_off", self.visit(headers={"X-No-Forward": "1"}))
        self.assertIsNone(self.next_job(wait=0).json()["job"])

    def test_the_old_way_of_registering_an_address_is_gone(self):
        self.assertEqual(self.post("/api/admin/set-fallback", {"secret": SECRET, "url": "https://x.example"}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
