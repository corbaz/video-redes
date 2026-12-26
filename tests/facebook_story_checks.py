import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from facebook import facebook_story
from facebook.facebook_story import find_story_video, resolve_story_url
from facebook.facebook_extractor import FacebookExtractor
from server import VideoDownloaderHandler

STORY_URL = "https://www.facebook.com/stories/1000000000000001/UzpfSVNDOjEyMzQ1Njc4OTA=/?view_single=1&source=share"
SHARE_URL = "https://www.facebook.com/share/1ExampleAb/"
REEL_URL = "https://www.facebook.com/reel/1000000000000002"
HD = "https://video.fna.fbcdn.net/o1/v/t2/f2/m366/hd.mp4?_nc_ht=x&oh=1"
SD = "https://video.fna.fbcdn.net/o1/v/t2/f2/m412/sd.mp4?_nc_ht=x&oh=2"


def _escaped(video_url):
    # Facebook embeds story data as JSON with escaped slashes.
    return video_url.replace("/", "\\/")


def _progressive(url, quality):
    return (f'{{"progressive_url":"{_escaped(url)}","failure_reason":null,'
            f'"metadata":{{"quality":"{quality}"}}}}')


class FindStoryVideoTests(unittest.TestCase):
    def test_prefers_hd_progressive_url_and_unescapes_it(self):
        html = f'"progressive_urls":[{_progressive(SD, "SD")},{_progressive(HD, "HD")}]'
        self.assertEqual(find_story_video(html), [HD, SD])

    def test_falls_back_to_sd_when_there_is_no_hd(self):
        html = f'"progressive_urls":[{_progressive(SD, "SD")}]'
        self.assertEqual(find_story_video(html), [SD])

    def test_returns_empty_when_the_page_has_no_video(self):
        self.assertEqual(find_story_video("<html>historia de foto</html>"), [])


class ResolveStoryUrlTests(unittest.TestCase):
    def test_story_url_is_returned_as_is_without_network(self):
        with mock.patch("facebook.facebook_story.requests.get") as get:
            self.assertEqual(resolve_story_url(STORY_URL), STORY_URL)
        get.assert_not_called()

    def test_share_link_redirecting_to_a_story_is_detected(self):
        resp = mock.Mock(status_code=302, headers={"location": STORY_URL})
        with mock.patch("facebook.facebook_story.requests.get", return_value=resp):
            self.assertEqual(resolve_story_url(SHARE_URL), STORY_URL)

    def test_share_link_redirecting_to_a_reel_is_not_a_story(self):
        resp = mock.Mock(status_code=302, headers={"location": REEL_URL})
        with mock.patch("facebook.facebook_story.requests.get", return_value=resp):
            self.assertIsNone(resolve_story_url(SHARE_URL))

    def test_share_resolution_errors_are_not_a_story(self):
        with mock.patch("facebook.facebook_story.requests.get", side_effect=OSError("down")):
            self.assertIsNone(resolve_story_url(SHARE_URL))

    def test_reel_url_is_not_a_story_and_makes_no_request(self):
        with mock.patch("facebook.facebook_story.requests.get") as get:
            self.assertIsNone(resolve_story_url(REEL_URL))
        get.assert_not_called()

    def test_only_http_facebook_hosts_are_stories(self):
        rejected = (
            "http://example.com/stories/x?facebook.com",
            "http://facebook.com.example.com/stories/1/",
            "http://notfacebook.com/stories/1/",
            "http://192.168.1.1/stories/?facebook.com",
            "file:///C:/stories/facebook.com",
            # Chromium reads "\\" as "/", so the real host here is example.com.
            "http://example.com\\@www.facebook.com/stories/1/",
            "http://user@www.facebook.com/stories/1/",
            # Redirector: the path only mentions a story.
            "https://l.facebook.com/l.php/stories/?u=http://example.com",
            "http://[facebook.com/stories/1/",
            # Chromium collapses dot segments, so these open /l.php.
            "https://facebook.com/stories/../l.php?u=http://example.com",
            "https://facebook.com/stories/%2e%2e/l.php?u=x",
            "https://facebook.com/stories/.%2E/l.php",
            "https://facebook.com/stories/./../l.php",
        )
        with mock.patch("facebook.facebook_story.requests.get") as get:
            for url in rejected:
                with self.subTest(url=url):
                    self.assertIsNone(resolve_story_url(url))
        get.assert_not_called()

    def test_a_link_without_a_story_id_is_not_a_story(self):
        # These would show the home account's own stories to anyone who asks.
        with mock.patch("facebook.facebook_story.requests.get") as get:
            for path in ("/stories/", "/stories/?view_single=1", "/stories//", "/stories/create/", "/stories/archive"):
                with self.subTest(path=path):
                    self.assertIsNone(resolve_story_url("https://www.facebook.com" + path))
        get.assert_not_called()

    def test_facebook_subdomains_are_stories(self):
        for host in ("facebook.com", "m.facebook.com", "WEB.facebook.com"):
            url = f"https://{host}/stories/1/abc/"
            with self.subTest(host=host):
                self.assertEqual(resolve_story_url(url), url)

    def test_share_link_on_another_host_is_never_requested(self):
        with mock.patch("facebook.facebook_story.requests.get") as get:
            self.assertIsNone(resolve_story_url("http://example.com/share/1/?facebook.com"))
        get.assert_not_called()

    def test_share_redirect_to_another_host_is_not_followed(self):
        resp = mock.Mock(status_code=302, headers={"location": "http://example.com/stories/1/"})
        with mock.patch("facebook.facebook_story.requests.get", return_value=resp) as get:
            self.assertIsNone(resolve_story_url(SHARE_URL))
        self.assertEqual(get.call_count, 1)

    def test_share_redirect_with_dot_segments_is_not_a_story(self):
        resp = mock.Mock(status_code=302, headers={"location": "https://www.facebook.com/stories/%2e%2e/l.php"})
        with mock.patch("facebook.facebook_story.requests.get", return_value=resp):
            self.assertIsNone(resolve_story_url(SHARE_URL))

    def test_reel_on_the_last_hop_is_not_logged_as_a_loop(self):
        hops = [mock.Mock(status_code=302, headers={"location": u}) for u in (SHARE_URL, SHARE_URL, REEL_URL)]
        out = io.StringIO()
        with mock.patch("facebook.facebook_story.requests.get", side_effect=hops), \
                contextlib.redirect_stdout(out):
            self.assertIsNone(resolve_story_url(SHARE_URL))
        self.assertEqual(out.getvalue(), "")

    def test_share_link_that_first_normalizes_the_host_is_detected(self):
        hops = [mock.Mock(status_code=301, headers={"location": SHARE_URL}),
                mock.Mock(status_code=302, headers={"location": STORY_URL})]
        with mock.patch("facebook.facebook_story.requests.get", side_effect=hops) as get:
            self.assertEqual(resolve_story_url("https://m.facebook.com/share/1ExampleAb/"), STORY_URL)
        self.assertEqual([c.args[0] for c in get.call_args_list],
                         ["https://m.facebook.com/share/1ExampleAb/", SHARE_URL])

    def test_share_redirect_loop_stops_and_is_logged(self):
        resp = mock.Mock(status_code=302, headers={"location": SHARE_URL})
        out = io.StringIO()
        with mock.patch("facebook.facebook_story.requests.get", return_value=resp) as get, \
                contextlib.redirect_stdout(out):
            self.assertIsNone(resolve_story_url(SHARE_URL))
        self.assertEqual(get.call_count, 3)
        self.assertIn("redirecciones", out.getvalue())

    def test_share_failures_are_logged(self):
        for name, patch_args, expected in (
            ("exception", {"side_effect": OSError("down")}, "down"),
            ("status", {"return_value": mock.Mock(status_code=429, headers={})}, "429"),
        ):
            out = io.StringIO()
            with self.subTest(name), contextlib.redirect_stdout(out), \
                    mock.patch("facebook.facebook_story.requests.get", **patch_args):
                self.assertIsNone(resolve_story_url(SHARE_URL))
                self.assertIn(expected, out.getvalue())


class ExtractStoryErrorTests(unittest.TestCase):
    """extract_story against a fake Playwright: no browser, network or cookies."""

    def run_story(self, goto_error=None, final_url=STORY_URL, html="<html></html>"):
        page = mock.Mock(url=final_url)
        page.goto.side_effect = goto_error
        page.content.return_value = html
        playwright = mock.MagicMock()
        browser = playwright.return_value.__enter__.return_value.chromium.launch.return_value
        browser.new_context.return_value.new_page.return_value = page
        modules = {"playwright": mock.Mock(), "playwright.sync_api": mock.Mock(sync_playwright=playwright)}
        with mock.patch.dict(sys.modules, modules), \
                mock.patch.object(facebook_story.ThreadsExtractor, "_playwright_cookies", return_value=[]), \
                contextlib.redirect_stdout(io.StringIO()):
            return facebook_story.extract_story(STORY_URL)

    def test_without_playwright_the_story_is_forwarded_to_the_home_backend(self):
        # None in sys.modules makes the import raise, as on Railway.
        with mock.patch.dict(sys.modules, {"playwright": None, "playwright.sync_api": None}):
            result = facebook_story.extract_story(STORY_URL)
        self.assertFalse(result["success"])
        self.assertTrue(result["needs_remote"])
        self.assertFalse(VideoDownloaderHandler._looks_login_gated(result["error"]))

    def test_failed_load_is_reported_as_a_load_error_not_as_a_missing_video(self):
        result = self.run_story(goto_error=TimeoutError("45000ms exceeded"))
        self.assertFalse(result["success"])
        self.assertIn("No se pudo cargar", result["error"])
        self.assertNotIn("foto", result["error"])
        self.assertNotIn("suggestion", result)
        # A load failure must not open the cookies modal or be forwarded.
        self.assertFalse(VideoDownloaderHandler._looks_login_gated(result["error"]))

    def test_page_that_loads_without_video_keeps_the_previous_message(self):
        result = self.run_story()
        self.assertIn("No se encontró video", result["error"])
        self.assertIn("24 horas", result["suggestion"])

    def test_login_page_keeps_the_login_message_even_if_the_load_timed_out(self):
        for error in (None, TimeoutError("45000ms exceeded")):
            with self.subTest(error=error):
                result = self.run_story(goto_error=error, final_url="https://www.facebook.com/login/?next=x")
                self.assertIn("iniciar sesión", result["error"])

    def test_video_found_after_a_slow_load_is_still_a_success(self):
        result = self.run_story(goto_error=TimeoutError("45000ms exceeded"), html=_progressive(HD, "HD"))
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["video_formats"][0]["url"], HD)


class FacebookExtractorRoutingTests(unittest.TestCase):
    def test_story_goes_to_the_story_extractor_and_skips_ytdlp(self):
        story_result = {"success": True, "data": {"video_formats": [{"url": HD}]}}
        ext = FacebookExtractor()
        with mock.patch.object(facebook_story, "extract_story", return_value=story_result) as story, \
                mock.patch.object(ext, "_extract_with_ytdlp") as ytdlp:
            self.assertEqual(ext.extract_info(STORY_URL), story_result)
        story.assert_called_once_with(STORY_URL)
        ytdlp.assert_not_called()

    def test_reel_keeps_the_previous_ytdlp_flow(self):
        ytdlp_result = {"success": True, "data": {"videoUrl": SD}}
        ext = FacebookExtractor()
        with mock.patch.object(facebook_story, "extract_story") as story, \
                mock.patch.object(ext, "_extract_with_ytdlp", return_value=ytdlp_result) as ytdlp:
            self.assertEqual(ext.extract_info(REEL_URL), ytdlp_result)
        ytdlp.assert_called_once_with(REEL_URL)
        story.assert_not_called()


if __name__ == "__main__":
    unittest.main()
