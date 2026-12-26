import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from server import VideoDownloaderHandler
from threads.threads_extractor import ThreadsExtractor

POST_URL = "https://www.threads.com/@example/post/ABC123?xmt=1"
VIDEO = "https://scontent.cdninstagram.com/o1/v/video.mp4?oh=1"


class ThreadsUrlGuardTests(unittest.TestCase):
    """extract_info against a fake Playwright: no browser, network or cookies."""

    def run_extractor(self, url, playwright_installed=True):
        page = mock.Mock(url=url)
        page.eval_on_selector.return_value = VIDEO
        page.title.return_value = "Example on Threads"
        playwright = mock.MagicMock()
        browser = playwright.return_value.__enter__.return_value.chromium.launch.return_value
        browser.new_context.return_value.new_page.return_value = page
        if playwright_installed:
            modules = {"playwright": mock.Mock(), "playwright.sync_api": mock.Mock(sync_playwright=playwright)}
        else:
            # None in sys.modules makes the import raise, as on Railway.
            modules = {"playwright": None, "playwright.sync_api": None}
        with mock.patch.dict(sys.modules, modules), \
                mock.patch.object(ThreadsExtractor, "_playwright_cookies", return_value=[]), \
                contextlib.redirect_stdout(io.StringIO()):
            return ThreadsExtractor().extract_info(url), page

    def test_links_outside_threads_never_reach_the_browser(self):
        rejected = (
            "http://example.com/x?threads.com",
            "http://threads.com.example.com/@a/post/1",
            "http://notthreads.net/@a/post/1",
            "http://192.168.1.1/?threads.net",
            "file:///C:/threads.com",
            "http://example.com\\@www.threads.com/@a/post/1",
            "http://user@www.threads.com/@a/post/1",
            "http://[threads.com/@a/post/1",
            # Meta's link redirector, not a post.
            "https://l.threads.com/?u=http://example.com",
        )
        for installed in (True, False):
            for url in rejected:
                with self.subTest(url=url, playwright=installed):
                    result, page = self.run_extractor(url, installed)
                    page.goto.assert_not_called()
                    self.assertFalse(result["success"])
                    # Neither forwarded to the home PC nor shown as a login problem.
                    self.assertNotIn("needs_remote", result)
                    self.assertFalse(VideoDownloaderHandler._looks_login_gated(result["error"]))

    def test_threads_posts_are_still_extracted(self):
        for url in (POST_URL,
                    "https://threads.com/@example/post/ABC123",
                    "https://www.threads.net/@example/post/ABC123",
                    "http://WWW.Threads.net/t/ABC123"):
            with self.subTest(url=url):
                result, page = self.run_extractor(url)
                self.assertEqual(page.goto.call_args.args, (url,))
                self.assertTrue(result["success"])
                self.assertEqual(result["data"]["video_formats"][0]["url"], VIDEO)

    def test_without_playwright_a_post_still_asks_for_the_home_backend(self):
        result, _ = self.run_extractor(POST_URL, playwright_installed=False)
        self.assertFalse(result["success"])
        self.assertTrue(result["needs_remote"])


if __name__ == "__main__":
    unittest.main()
