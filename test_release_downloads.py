import hashlib
import os
from pathlib import Path
import shutil
import unittest
import subprocess

from _release_test_utils import BINARY, ROOT, TAG, VERSION, ReleaseServer
from test_install import InstallerCase


@unittest.skipIf(os.name == "nt", "POSIX download installer is for macOS/Linux")
class PosixDownloadTests(InstallerCase):
    def run_download(self, server, extra=(), env=None):
        return subprocess.run([
            "/bin/sh", str(ROOT / "install.sh"), "--prefix", str(self.prefix),
            "--base-url", server.base_url, *extra,
        ], cwd=self.root, env=env, capture_output=True, text=True, timeout=15)

    def install_old_binary(self):
        self.installed.parent.mkdir(parents=True)
        shutil.copyfile(BINARY, self.installed)
        self.installed.chmod(0o755)

    def assert_old_unchanged(self):
        self.assertEqual(hashlib.sha256(self.installed.read_bytes()).digest(),
                         hashlib.sha256(BINARY.read_bytes()).digest())

    def test_latest_installs_verified_binary_and_license_notices(self):
        with ReleaseServer() as server:
            result = self.run_download(server)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assert_installed()
            notice = self.prefix / "share" / "ffcompress" / TAG / "THIRD_PARTY_LICENSES.txt"
            self.assertEqual(notice.read_bytes(), server.files[server.asset + ".LICENSES.txt"])
            self.assertEqual(server.requests.count(("HEAD", "/releases/latest")), 1)
            gets = [path for method, path in server.requests if method == "GET"]
            self.assertEqual(len(gets), 3)
            self.assertTrue(all(path.startswith(f"/releases/download/{TAG}/") for path in gets))
        self.assert_encoding(through_path=True)

    def test_default_download_needs_no_rust_cargo_or_python(self):
        tools = self.root / "only-runtime-tools"
        tools.mkdir()
        for name in ("dirname", "ffmpeg", "ffprobe", "curl", "uname", "sysctl", "awk", "grep",
                     "cp", "chmod", "mv", "mkdir", "mktemp", "rm", "shasum", "sha256sum"):
            actual = shutil.which(name)
            if actual:
                (tools / name).symlink_to(actual)
        env = dict(os.environ, PATH=str(tools))
        for name in ("cargo", "rustc", "python", "python3"):
            self.assertIsNone(shutil.which(name, path=env["PATH"]))
        with ReleaseServer() as server:
            result = self.run_download(server, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_installed()

    def test_explicit_version_never_resolves_latest(self):
        with ReleaseServer() as server:
            result = self.run_download(server, extra=("--version", TAG))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(any(path == "/releases/latest" for _, path in server.requests))
        self.assert_installed()

    def test_corrupt_binary_or_notices_cannot_replace_existing_install(self):
        self.install_old_binary()
        for suffix in ("", ".LICENSES.txt"):
            with self.subTest(suffix=suffix), ReleaseServer() as server:
                server.files[server.asset + suffix] += b"corruption"
                result = self.run_download(server)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("SHA-256 mismatch", result.stderr)
                self.assert_old_unchanged()
                self.assertFalse((self.prefix / "share").exists())

    def test_missing_assets_fail_without_source_fallback_or_replacement(self):
        self.install_old_binary()
        for suffix in ("", ".LICENSES.txt", ".sha256"):
            with self.subTest(suffix=suffix), ReleaseServer() as server:
                del server.files[server.asset + suffix]
                result = self.run_download(server)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("could not be downloaded", result.stderr)
                self.assertNotIn("Compiling", result.stderr)
                self.assert_old_unchanged()

    def test_manifest_rejects_duplicates_extra_paths_and_bad_hashes(self):
        self.install_old_binary()
        for kind in ("duplicate", "extra", "missing", "malformed"):
            with self.subTest(kind=kind), ReleaseServer() as server:
                original = server.files[server.asset + ".sha256"]
                first = original.splitlines(keepends=True)[0]
                invalid = {
                    "duplicate": first + first,
                    "extra": original + b"0" * 64 + b"  ../../unrelated\n",
                    "missing": first,
                    "malformed": original.replace(first.split()[0], b"not-a-sha256"),
                }[kind]
                server.files[server.asset + ".sha256"] = invalid
                result = self.run_download(server)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("invalid SHA-256 manifest", result.stderr)
                self.assert_old_unchanged()

    def test_crlf_manifest_and_uppercase_hashes_are_supported(self):
        with ReleaseServer() as server:
            original = server.files[server.asset + ".sha256"].decode().splitlines()
            server.files[server.asset + ".sha256"] = "".join(
                line.split()[0].upper() + "  " + line.split()[1] + "\r\n" for line in original
            ).encode()
            result = self.run_download(server)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_installed()

    def test_valid_checksums_but_wrong_release_version_is_rejected(self):
        self.install_old_binary()
        with ReleaseServer() as server:
            server.tag = "v999.0.0"
            result = self.run_download(server, extra=("--version", server.tag))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match release", result.stderr)
        self.assert_old_unchanged()
        self.assertFalse((self.prefix / "share").exists())

    def test_notice_symlink_is_not_followed_and_binary_is_preserved(self):
        self.install_old_binary()
        unrelated = self.root / "unrelated.txt"
        unrelated.write_text("leave this alone")
        notices = self.prefix / "share" / "ffcompress" / TAG / "THIRD_PARTY_LICENSES.txt"
        notices.parent.mkdir(parents=True)
        notices.symlink_to(unrelated)
        with ReleaseServer() as server:
            result = self.run_download(server)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(unrelated.read_text(), "leave this alone")
        self.assertTrue(notices.is_symlink())
        self.assert_old_unchanged()

    def test_invalid_tags_modes_and_remote_http_are_rejected_before_download(self):
        for extra in (("--version", "../v0.1.0"), ("--version", "main"),
                      ("--repository", "../repo"), ("--from-source", "--binary", str(BINARY)),
                      ("--base-url", "http://example.invalid/repository")):
            with self.subTest(extra=extra), ReleaseServer() as server:
                result = self.run_download(server, extra=extra)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(server.requests)
                self.assertFalse(self.installed.exists())


if __name__ == "__main__":
    unittest.main()
