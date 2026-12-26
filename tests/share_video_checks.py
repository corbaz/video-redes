import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import imageio_ffmpeg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import server
from common import share_video
from common.share_video import make_share_version, probe, target_kbps

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


class ScratchTests(unittest.TestCase):
    def setUp(self):
        self.scratch = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.scratch, ignore_errors=True)

    def clip(self, name, size, codec="libx264", kbps=4000, audio=True):
        path = self.scratch / name
        cmd = [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=30:duration=2"]
        if audio:
            cmd += ["-f", "lavfi", "-i", "sine=duration=2", "-c:a", "aac"]
        cmd += ["-c:v", codec, "-b:v", f"{kbps}k", "-pix_fmt", "yuv420p"]
        cmd += ["-preset", "ultrafast"] if codec == "libx264" else []
        subprocess.run(cmd + [str(path)], check=True, timeout=60)
        return path


class ShareVersionTests(ScratchTests):
    def test_a_heavy_vertical_video_becomes_a_lighter_720p_h264(self):
        source = self.clip("in.mp4", "1080x1920", kbps=12000)
        before, seen = source.stat().st_size, []
        result = Path(make_share_version(str(source), on_progress=seen.append))
        info = probe(str(result))
        self.assertEqual((info["width"], info["height"], info["vcodec"], info["acodec"]), (720, 1280, "h264", "aac"))
        self.assertLess(result.stat().st_size, before / 2)
        self.assertAlmostEqual(info["duration"], 2, delta=0.2)
        self.assertFalse(source.exists(), "the original temporary file must not be left behind")
        self.assertTrue(seen and all(0 <= p <= 100 for p in seen))

    def test_a_horizontal_video_is_limited_by_its_height(self):
        info = probe(make_share_version(str(self.clip("in.mp4", "1920x1080", kbps=12000))))
        self.assertEqual((info["width"], info["height"]), (1280, 720))

    def test_a_rotated_phone_video_is_measured_as_it_is_seen(self):
        # Stored as 1920x1080 plus a rotation, shown as 1080x1920.
        flat, rotated = self.clip("flat.mp4", "1920x1080", kbps=12000), self.scratch / "in.mp4"
        subprocess.run([FFMPEG, "-y", "-v", "error", "-display_rotation", "90", "-i", str(flat), "-c", "copy",
                        str(rotated)], check=True, timeout=60)
        self.assertEqual(probe(str(rotated))["width"], 1920)
        info = probe(make_share_version(str(rotated)))
        self.assertEqual((info["width"], info["height"]), (720, 1280))

    def test_a_light_video_in_another_codec_is_converted_without_enlarging_it(self):
        # Many apps cannot play the source codec, whatever its size.
        info = probe(make_share_version(str(self.clip("in.mp4", "362x640", codec="mpeg4", kbps=300))))
        self.assertEqual((info["width"], info["height"], info["vcodec"]), (362, 640, "h264"))

    def test_a_video_without_audio_is_converted(self):
        info = probe(make_share_version(str(self.clip("in.mp4", "1080x1920", audio=False))))
        self.assertEqual((info["vcodec"], info["acodec"]), ("h264", None))

    def test_a_video_that_is_already_light_is_left_untouched(self):
        source = self.clip("in.mp4", "720x1280", kbps=600)
        content = source.read_bytes()
        self.assertEqual(make_share_version(str(source)), str(source))
        self.assertEqual(source.read_bytes(), content)

    def test_a_compatible_video_over_the_limit_is_still_converted(self):
        # Its bitrate is close to the target, but the file does not fit.
        source = self.clip("in.mp4", "720x1280", kbps=600)
        self.assertEqual(make_share_version(str(source)), str(source), "light enough while it fits")
        limit = int(source.stat().st_size * 0.95)
        with mock.patch.object(share_video, "MAX_BYTES", limit):
            result = make_share_version(str(source))
        self.assertNotEqual(result, str(source))
        # MAX_BYTES leaves a margin under Chrome's 50 MB for bursts like this one.
        self.assertLess(os.path.getsize(result), limit * 50 / 46)

    def test_a_failed_conversion_keeps_the_original(self):
        source = self.scratch / "broken.mp4"
        source.write_bytes(b"not a video")
        self.assertEqual(make_share_version(str(source)), str(source))
        with mock.patch.object(share_video, "_video_args", return_value=["-c:v", "no_such_encoder"]):
            clip = self.clip("in.mp4", "1080x1920")
            self.assertEqual(make_share_version(str(clip)), str(clip))
        self.assertEqual(sorted(p.name for p in self.scratch.iterdir()), ["broken.mp4", "in.mp4"])

    def test_cancelling_stops_the_conversion_and_leaves_no_files(self):
        source = self.clip("in.mp4", "1080x1920")
        with self.assertRaisesRegex(Exception, "^DownloadCancelled$"):
            make_share_version(str(source), is_cancelled=lambda: True)
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_long_videos_lower_the_bitrate_to_fit_and_very_long_ones_are_not_converted(self):
        self.assertEqual(target_kbps(154), 1000)
        ten_minutes = target_kbps(600)
        self.assertLess(ten_minutes, 1000)
        self.assertLess((ten_minutes + 96) * 1000 / 8 * 600, 50 * 1024 * 1024)
        self.assertIsNone(target_kbps(3600))


class StuckConversionTests(ScratchTests):
    """There are only two slots: nothing may hold one, or wait for one, forever."""

    # Alive and printing like ffmpeg, but never advancing. It ends by itself.
    STUCK = "import time\nfor _ in range(400): print('out_time_us=0'); time.sleep(.05)"
    SILENT = "import time; time.sleep(20)"

    def finish(self, *args, **kwargs):
        """make_share_version, failing instead of hanging when it never returns."""
        outcome = {}

        def work():
            try:
                outcome["value"] = make_share_version(*args, **kwargs)
            except Exception as error:  # re-raised below, in the test's thread
                outcome["error"] = error

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        thread.join(10)
        self.assertFalse(thread.is_alive(), "still blocked")
        if "error" in outcome:
            raise outcome["error"]
        return outcome["value"]

    def instead_of_ffmpeg(self, *command):
        return mock.patch.object(share_video, "_command", return_value=list(command))

    def test_a_stuck_conversion_delivers_the_original_and_frees_its_slot(self):
        source = str(self.clip("in.mp4", "1080x1920"))
        with mock.patch.object(share_video, "_SLOTS", threading.Semaphore(1)):
            with mock.patch.object(share_video, "STALL_SECONDS", 1), \
                    self.instead_of_ffmpeg(sys.executable, "-u", "-c", self.STUCK):
                self.assertEqual(self.finish(source), source)
            self.assertEqual(probe(self.finish(source))["width"], 720)

    def test_a_conversion_that_prints_nothing_can_be_cancelled(self):
        source = str(self.clip("in.mp4", "1080x1920"))
        with self.instead_of_ffmpeg(sys.executable, "-c", self.SILENT), \
                self.assertRaisesRegex(Exception, "^DownloadCancelled$"):
            self.finish(source, is_cancelled=mock.Mock(side_effect=[False] + [True] * 50))
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_waiting_for_a_slot_can_be_cancelled(self):
        source = str(self.clip("in.mp4", "1080x1920"))
        with mock.patch.object(share_video, "_SLOTS", threading.Semaphore(0)), \
                self.assertRaisesRegex(Exception, "^DownloadCancelled$"):
            self.finish(source, is_cancelled=mock.Mock(side_effect=[False] + [True] * 50))
        self.assertEqual(list(self.scratch.iterdir()), [])

    def test_a_long_queue_delivers_the_original(self):
        source = str(self.clip("in.mp4", "1080x1920"))
        with mock.patch.object(share_video, "_SLOTS", threading.Semaphore(0)), \
                mock.patch.object(share_video, "QUEUE_SECONDS", 1), \
                self.assertLogs(share_video.logger, "WARNING"):
            self.assertEqual(self.finish(source), source)
        self.assertTrue(os.path.exists(source))

    def test_ffmpeg_not_answering_or_not_starting_delivers_the_original(self):
        source = str(self.clip("in.mp4", "1080x1920"))
        for error in (subprocess.TimeoutExpired("ffmpeg", 60), OSError("no memory")):
            with self.subTest(error=error), mock.patch.object(share_video.subprocess, "run", side_effect=error):
                self.assertEqual(self.finish(source), source)
        with self.instead_of_ffmpeg(str(self.scratch / "missing.exe")):
            self.assertEqual(self.finish(source), source)
        self.assertEqual([p.name for p in self.scratch.iterdir()], ["in.mp4"])


class ShareTaskTests(ScratchTests):
    """process_download_task with a fake yt-dlp that writes a local clip."""

    def run_task(self, **kwargs):
        clip, seen = self.clip("source.mp4", "1080x1920", kbps=12000), {}

        class FakeYoutubeDL:
            def __init__(self, opts):
                seen.update(opts)

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def download(self, _urls):
                shutil.copy(clip, seen["outtmpl"].replace("%(ext)s", "mp4"))

        task = {"status": "starting", "progress": 0, "file_path": None, "filename": "a.mp4", "error": None}
        cwd = os.getcwd()
        os.chdir(self.scratch)
        self.addCleanup(os.chdir, cwd)
        with mock.patch.object(server, "YoutubeDL", FakeYoutubeDL), mock.patch.dict(server.download_tasks, {"t": task}):
            handler = object.__new__(server.VideoDownloaderHandler)
            handler.process_download_task("t", "https://www.facebook.com/reel/1", "a.mp4", "source", **kwargs)
        return task, seen, clip

    def test_download_keeps_the_best_quality_untouched(self):
        task, opts, clip = self.run_task()
        self.assertEqual((task["status"], task["progress"], task["error"]), ("completed", 100, None))
        self.assertEqual(Path(task["file_path"]).read_bytes(), clip.read_bytes())
        self.assertNotIn("format_sort", opts)

    def test_share_asks_for_720p_and_delivers_the_light_version(self):
        task, opts, clip = self.run_task(for_share=True)
        self.assertEqual((task["status"], task["progress"], task["error"]), ("completed", 100, None))
        self.assertEqual(opts["format_sort"][0], "res:720")
        self.assertEqual(probe(task["file_path"])["width"], 720)
        self.assertLess(os.path.getsize(task["file_path"]), clip.stat().st_size / 2)


if __name__ == "__main__":
    unittest.main()
