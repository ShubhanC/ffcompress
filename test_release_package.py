import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from _release_test_utils import BINARY, TAG, asset_name, host_target

ROOT = Path(__file__).resolve().parent
PACKAGER = ROOT / "scripts" / "package_release.py"


@unittest.skipUnless(BINARY.is_file(), "native ffcompress fixture is unavailable")
@unittest.skipUnless(shutil.which("cargo") and shutil.which("rustc"), "Rust toolchain is unavailable")
class ReleasePackageTests(unittest.TestCase):
    def package(self, output: Path, tag: str = TAG) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                str(PACKAGER),
                "--target",
                host_target(),
                "--binary",
                str(BINARY),
                "--output",
                str(output),
                "--tag",
                tag,
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
        )

    def test_packages_native_binary_notices_and_hash_manifest(self):
        with tempfile.TemporaryDirectory(prefix="ffcompress-release-package-") as directory:
            output = Path(directory) / "assets"
            result = self.package(output)
            self.assertEqual(result.returncode, 0, result.stderr)
            asset = output / asset_name(host_target())
            notices = output / f"{asset.name}.LICENSES.txt"
            manifest = output / f"{asset.name}.sha256"
            self.assertTrue(asset.is_file())
            self.assertTrue(notices.is_file())
            self.assertTrue(manifest.is_file())
            self.assertEqual(asset.read_bytes(), BINARY.read_bytes())
            self.assertIn(b"MIT License", notices.read_bytes())
            self.assertRegex(notices.read_text(encoding="utf-8"), r"Dependency: (?:clap|ctrlc) ")
            self.assertIn("Rust standard library", notices.read_text(encoding="utf-8"))
            rows = manifest.read_text(encoding="ascii").splitlines()
            self.assertEqual(rows, [
                f"{hashlib.sha256(asset.read_bytes()).hexdigest()}  {asset.name}",
                f"{hashlib.sha256(notices.read_bytes()).hexdigest()}  {notices.name}",
            ])
            version = subprocess.run([str(asset), "--version"], text=True, capture_output=True, check=True)
            self.assertEqual(version.stdout.strip(), f"ffcompress {TAG[1:]}")

    def test_rejects_cargo_tag_mismatch_without_output(self):
        with tempfile.TemporaryDirectory(prefix="ffcompress-release-package-") as directory:
            output = Path(directory) / "assets"
            result = self.package(output, "v99.99.99")
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
