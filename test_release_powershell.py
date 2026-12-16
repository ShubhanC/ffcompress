import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from _release_test_utils import BINARY, ROOT, TAG, ReleaseServer

PWSH = os.environ.get("PWSH_BIN") or shutil.which("pwsh")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@unittest.skipUnless(PWSH, "PowerShell runtime unavailable")
class PowerShellReleaseInstallerTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="ffcompress-pwsh-release-")
        self.prefix = Path(self.workspace.name) / "prefix with spaces"
        self.installed = self.prefix / "bin" / ("ffcompress.exe" if os.name == "nt" else "ffcompress")
        self.original = digest(BINARY)

    def tearDown(self):
        self.assertEqual(digest(BINARY), self.original)
        self.assertFalse(list(self.prefix.rglob(".ffcompress-install-*")))
        self.workspace.cleanup()

    def run_installer(self, server, *extra, env=None):
        args = [
            PWSH,
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(ROOT / "install.ps1"),
            "-Prefix",
            str(self.prefix),
            "-NoPathUpdate",
        ]
        if "-BaseUrl" not in extra:
            args.extend(["-BaseUrl", server.base_url])
        args.extend(extra)
        return subprocess.run(
            args,
            cwd=ROOT,
            env=env or os.environ.copy(),
            capture_output=True,
            text=True,
            timeout=90,
        )

    def assert_installed(self):
        self.assertEqual(digest(self.installed), self.original)
        result = subprocess.run(
            [str(self.installed), "--version"],
            cwd=self.prefix,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(result.stdout.strip(), "ffcompress " + TAG[1:])
        notice = self.prefix / "share" / "ffcompress" / TAG / "THIRD_PARTY_LICENSES.txt"
        self.assertEqual(notice.read_bytes(), (ROOT / "LICENSE").read_bytes())

    def test_latest_download_selects_native_asset_without_cargo(self):
        cargo = shutil.which("cargo")
        env = os.environ.copy()
        if cargo:
            cargo_dir = str(Path(cargo).parent)
            env["PATH"] = os.pathsep.join(
                entry for entry in env.get("PATH", "").split(os.pathsep) if entry != cargo_dir
            )
        with ReleaseServer() as server:
            result = self.run_installer(server, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assert_installed()
            self.assertIn(("HEAD", "/releases/latest"), server.requests)
            self.assertIn(("GET", "/releases/download/" + TAG + "/" + server.asset), server.requests)

    def test_explicit_tag_skips_latest_resolution(self):
        with ReleaseServer() as server:
            result = self.run_installer(server, "-Version", TAG)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assert_installed()
            self.assertNotIn(("HEAD", "/releases/latest"), server.requests)
            self.assertIn(("GET", "/releases/download/" + TAG + "/" + server.asset), server.requests)

    def test_integrity_failure_preserves_existing_install(self):
        with ReleaseServer() as server:
            self.assertEqual(self.run_installer(server).returncode, 0)
            old = self.installed.read_bytes()
            server.files[server.asset] = b"corrupt release binary"
            result = self.run_installer(server)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.installed.read_bytes(), old)

    def test_missing_artifact_preserves_existing_install_and_cleans_stage(self):
        with ReleaseServer() as server:
            self.assertEqual(self.run_installer(server).returncode, 0)
            old = self.installed.read_bytes()
            server.files.pop(server.asset + ".LICENSES.txt")
            result = self.run_installer(server)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.installed.read_bytes(), old)
            self.assertFalse(list(self.prefix.rglob(".ffcompress-install-*")))

    def test_malformed_manifest_preserves_existing_install(self):
        with ReleaseServer() as server:
            self.assertEqual(self.run_installer(server).returncode, 0)
            old = self.installed.read_bytes()
            server.files[server.asset + ".sha256"] += b"extra\n"
            result = self.run_installer(server)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(self.installed.read_bytes(), old)

    def test_http_non_loopback_and_mutually_exclusive_modes_are_rejected(self):
        with ReleaseServer() as server:
            result = self.run_installer(server, "-BaseUrl", "http://example.com/repo")
            self.assertNotEqual(result.returncode, 0)
            result = self.run_installer(server, "-FromSource", "-Binary", str(BINARY))
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(self.installed.exists())


if __name__ == "__main__":
    unittest.main()
