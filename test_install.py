import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent
EXE = "ffcompress.exe" if os.name == "nt" else "ffcompress"
BINARY = Path(os.environ.get("FFCOMPRESS_TEST_BINARY", str(ROOT / EXE))).resolve()
PWSH = os.environ.get("PWSH_BIN") or shutil.which("pwsh")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class InstallerCase(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="ffcompress-install-tests-")
        self.root = Path(self.workspace.name)
        self.prefix = self.root / "O'Brien install with spaces"
        self.installed = self.prefix / "bin" / EXE
        self.original = digest(BINARY)

    def tearDown(self):
        self.assertEqual(digest(BINARY), self.original)
        self.assertEqual(list(self.prefix.glob("bin/.ffcompress-install-*")), [])
        self.workspace.cleanup()

    def assert_installed(self):
        self.assertEqual(digest(self.installed), self.original)
        version = subprocess.run([str(self.installed), "--version"], cwd=self.root,
                                 capture_output=True, text=True, check=True)
        self.assertRegex(version.stdout.strip(), r"^ffcompress \d+\.\d+\.\d+")


    def assert_encoding(self, through_path=False):
        source = self.root / "input video.mkv"
        output = self.root / "output video.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
            "testsrc2=size=256x144:rate=12:duration=2", "-c:v", "ffv1", str(source),
        ], check=True)
        env = dict(os.environ, PATH=str(self.installed.parent) + os.pathsep + os.environ["PATH"])
        program = "ffcompress" if through_path else str(self.installed)
        result = subprocess.run([
            program, "-i", str(source), "--size", "30k", "-o", str(output),
            "--preset", "ultrafast",
        ], cwd=self.root, env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLessEqual(output.stat().st_size, 30_000)
        info = subprocess.run([
            "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(output),
        ], capture_output=True, text=True, check=True)
        self.assertAlmostEqual(float(json.loads(info.stdout)["format"]["duration"]), 2, delta=0.1)


@unittest.skipIf(os.name == "nt", "POSIX installer is for macOS/Linux")
class PosixInstallerTests(InstallerCase):
    def run_installer(self, binary=True, extra=(), env=None):
        args = ["/bin/sh", str(ROOT / "install.sh"), "--prefix", str(self.prefix)]
        if binary:
            args += ["--binary", str(BINARY)]
        elif "--binary" not in extra:
            args += ["--from-source"]
        return subprocess.run(args + list(extra), cwd=self.root, env=env,
                              capture_output=True, text=True, timeout=90)

    def test_prebuilt_install_and_repeat_upgrade(self):
        for _ in range(2):
            result = self.run_installer()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assert_installed()
        sibling = self.installed.with_name("unrelated-file")
        sibling.write_text("keep me")
        self.assertEqual(self.run_installer().returncode, 0)
        self.assertEqual(sibling.read_text(), "keep me")

    def test_source_install_uses_checkout_from_another_directory(self):
        result = self.run_installer(binary=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_encoding()

    def test_wrong_or_missing_binary_does_not_replace_installed_program(self):
        self.assertEqual(self.run_installer().returncode, 0)
        for wrong in ["/usr/bin/true", str(self.root / "missing")]:
            result = self.run_installer(extra=("--binary", wrong))
            self.assertNotEqual(result.returncode, 0)
            self.assert_installed()

    def test_refuses_symlink_and_directory_destinations(self):
        self.installed.parent.mkdir(parents=True)
        other = self.root / "unrelated"
        other.write_text("untouched")
        self.installed.symlink_to(other)
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.installed.is_symlink())
        self.assertEqual(other.read_text(), "untouched")
        self.installed.unlink()
        self.installed.mkdir()
        self.assertNotEqual(self.run_installer().returncode, 0)
        self.assertTrue(self.installed.is_dir())

    def test_missing_dependencies_and_invalid_arguments_leave_no_install(self):
        tools = self.root / "tools"
        tools.mkdir()
        (tools / "dirname").symlink_to(shutil.which("dirname"))
        env = dict(os.environ, PATH=str(tools))
        result = self.run_installer(env=env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ffmpeg is missing", result.stderr)
        self.assertFalse(self.installed.exists())
        for extra in [("--unknown",), ("--prefix",)]:
            self.assertNotEqual(self.run_installer(extra=extra).returncode, 0)
            self.assertFalse(self.installed.exists())
        for tool in ["ffmpeg", "ffprobe"]:
            (tools / tool).symlink_to(shutil.which(tool))
        result = self.run_installer(binary=False, env=env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Cargo is missing", result.stderr)
        self.assertFalse(self.installed.exists())

    def test_installed_command_encodes_from_another_directory(self):
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_encoding(through_path=True)


@unittest.skipUnless(PWSH, "PowerShell runtime unavailable")
class PowerShellInstallerTests(InstallerCase):
    def run_installer(self, binary=True, extra=(), env=None):
        args = [PWSH, "-NoProfile", "-NonInteractive", "-File", str(ROOT / "install.ps1"),
                "-Prefix", str(self.prefix), "-NoPathUpdate"]
        if binary:
            args += ["-Binary", str(BINARY)]
        elif "-Binary" not in extra:
            args += ["-FromSource"]
        return subprocess.run(args + list(extra), cwd=self.root, env=env,
                              capture_output=True, text=True, timeout=90)

    def test_prebuilt_install_and_repeat_upgrade(self):
        for _ in range(2):
            result = self.run_installer()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assert_installed()

    def test_missing_binary_preserves_installed_program(self):
        self.assertEqual(self.run_installer().returncode, 0)
        result = self.run_installer(binary=False, extra=("-Binary", str(self.root / "missing")))
        self.assertNotEqual(result.returncode, 0)
        self.assert_installed()

    def test_refuses_directory_destination(self):
        self.installed.mkdir(parents=True)
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.installed.is_dir())

    @unittest.skipUnless(os.name == "nt", "Windows source installation is exercised on native CI")
    def test_windows_source_install(self):
        result = self.run_installer(binary=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_encoding()


if __name__ == "__main__":
    unittest.main()
