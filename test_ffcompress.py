import hashlib
import json
from pathlib import Path
import signal
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).with_name("ffcompress")


def probe(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class CompressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workspace = tempfile.TemporaryDirectory(prefix="ffcompress-tests-")
        cls.root = Path(cls.workspace.name)
        cls.source = cls.root / "input with 'quotes'.mkv"
        # Real, lossless source so the wrapper must actually reduce its size.
        subprocess.run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
            "-f", "lavfi", "-i", "testsrc2=size=256x144:rate=12:duration=2",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-c:v", "ffv1", "-c:a", "flac", str(cls.source),
        ], check=True)
        cls.original_digest = digest(cls.source)
        cls.silent = cls.root / "silent.mkv"
        subprocess.run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
            "-i", str(cls.source), "-map", "0:v:0", "-c", "copy", str(cls.silent),
        ], check=True)
        cls.short = cls.root / "one-frame.mkv"
        subprocess.run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
            "-f", "lavfi", "-i", "testsrc2=size=16x16:rate=10:duration=0.1",
            "-c:v", "ffv1", str(cls.short),
        ], check=True)
        cls.small_mp4 = cls.root / "already-small.mp4"
        subprocess.run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
            "-i", str(cls.source), "-c:v", "libx264", "-preset", "ultrafast",
            "-c:a", "aac", str(cls.small_mp4),
        ], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def setUp(self):
        self.case = tempfile.TemporaryDirectory(dir=self.root)
        self.directory = Path(self.case.name)
        self.output = self.directory / "output with 'quotes'.mp4"

    def tearDown(self):
        self.assertEqual(digest(self.source), self.original_digest, "input was modified")
        self.assertEqual(list(self.directory.glob(".ffcompress-*")), [], "temporary work leaked")
        self.case.cleanup()

    def command(self, source=None, size="50k", output=None, extra=()):
        return [str(SCRIPT), "-i", str(source or self.source), "--size", size,
                "-o", str(output or self.output), "--preset", "ultrafast", *extra]

    def run_cli(self, **kwargs):
        return subprocess.run(self.command(**kwargs), capture_output=True, text=True, timeout=15)

    def assert_video(self, path, maximum, audio=True):
        self.assertLessEqual(path.stat().st_size, maximum)
        info = probe(path)
        video = [s for s in info["streams"] if s["codec_type"] == "video"]
        self.assertEqual(video[0]["codec_name"], "h264")
        self.assertAlmostEqual(float(video[0]["duration"]), 2, delta=0.1)
        sound = [s for s in info["streams"] if s["codec_type"] == "audio"]
        self.assertEqual(bool(sound), audio)
        if audio:
            self.assertEqual(sound[0]["codec_name"], "aac")

    def test_real_video_and_audio_fit_without_shortening(self):
        self.assertGreater(self.source.stat().st_size, 50_000)
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Pass 1", result.stderr)
        self.assertIn("Pass 2", result.stderr)
        self.assert_video(self.output, 50_000)

    def test_video_without_audio(self):
        result = self.run_cli(source=self.silent, size="30k")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_video(self.output, 30_000, audio=False)

    def test_explicit_audio_controls(self):
        for options, expects_audio in [(("--no-audio",), False), (("--audio-bitrate", "32k"), True)]:
            with self.subTest(options=options):
                output = self.directory / f"audio-{expects_audio}.mp4"
                result = self.run_cli(output=output, size="30k", extra=options)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assert_video(output, 30_000, audio=expects_audio)

    def test_requested_15m_copies_an_already_fitting_mp4_exactly(self):
        result = self.run_cli(source=self.small_mp4, size="15m")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("copying unchanged", result.stderr)
        self.assertEqual(digest(self.output), digest(self.small_mp4))
        self.assertNotEqual(self.output.stat().st_ino, self.small_mp4.stat().st_ino)

    def test_units_and_invalid_sizes(self):
        for text, expected in [("15m", 15_000_000), ("15MB", 15_000_000),
                               ("15MiB", 15_728_640), ("0.5g", 500_000_000)]:
            result = self.run_cli(source=self.small_mp4, size=text)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"limit {expected} bytes", result.stdout)
            self.output.unlink()
        for text in ["0", "-1m", "nan", "inf", "15oops", "15mb trailing"]:
            result = self.run_cli(size=text)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(self.output.exists())

    def test_existing_output_and_dangling_symlink_are_not_overwritten(self):
        self.output.write_bytes(b"existing file")
        result = self.run_cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.output.read_bytes(), b"existing file")
        self.output.unlink()
        self.output.symlink_to(self.directory / "missing-target")
        result = self.run_cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.output.is_symlink())
        self.assertFalse((self.directory / "missing-target").exists())

    def test_input_cannot_be_output(self):
        result = self.run_cli(source=self.small_mp4, output=self.small_mp4)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("different files", result.stderr)

    def test_invalid_output_and_conflicting_audio_options(self):
        for output, extra in [
            (self.directory / "output.webm", ()),
            (self.directory / "missing-parent" / "output.mp4", ()),
            (self.output, ("--no-audio", "--audio-bitrate", "32k")),
        ]:
            result = self.run_cli(output=output, extra=extra)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(output.exists())

    def test_missing_and_invalid_inputs_leave_no_output(self):
        broken = self.directory / "broken.mp4"
        broken.write_bytes(b"not a video")
        for source in [self.directory / "missing.mp4", broken]:
            result = self.run_cli(source=source)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(self.output.exists())

    def test_impossible_audio_budget_fails_without_output(self):
        result = self.run_cli(size="1k")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Size budget is too small", result.stderr)
        self.assertFalse(self.output.exists())

    def test_measured_oversize_never_publishes_an_oversized_file(self):
        # A one-frame source permits a usable bitrate, but MP4/H.264 overhead exceeds 1000 bytes.
        result = self.run_cli(source=self.short, size="1k")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("above the 1000-byte limit", result.stderr)
        self.assertFalse(self.output.exists())

    def test_concurrent_saves_cannot_replace_each_other(self):
        command = self.command()
        first = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        second = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        a = first.communicate(timeout=15)
        b = second.communicate(timeout=15)
        self.assertEqual(sorted([first.returncode, second.returncode]), [0, 1], (a, b))
        self.assert_video(self.output, 50_000)

    def test_cancellation_cleans_up_without_publishing(self):
        process = subprocess.Popen(self.command(), stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        try:
            while True:
                line = process.stderr.readline()
                self.assertTrue(line, "process ended before encoding began")
                if "Pass 1:" in line:
                    break
            process.send_signal(signal.SIGTERM)
            process.communicate(timeout=10)
            self.assertEqual(process.returncode, 130)
            self.assertFalse(self.output.exists())
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()


if __name__ == "__main__":
    unittest.main()
