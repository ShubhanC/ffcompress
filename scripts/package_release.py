#!/usr/bin/env python3
"""Build the raw release assets and their complete license/checksum sidecars."""
from __future__ import annotations

import argparse
import hashlib
import html.parser
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import tomllib

TARGETS = {
    "x86_64-apple-darwin": False,
    "aarch64-apple-darwin": False,
    "x86_64-unknown-linux-musl": False,
    "aarch64-unknown-linux-musl": False,
    "x86_64-pc-windows-msvc": True,
    "aarch64-pc-windows-msvc": True,
}
TAG_RE = re.compile(r"^v[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?$")


class PackageError(RuntimeError):
    pass


def asset_name(target: str) -> str:
    if target not in TARGETS:
        raise PackageError(f"unsupported release target: {target}")
    return f"ffcompress-{target}" + (".exe" if TARGETS[target] else "")


def read_project_version(root: Path) -> str:
    try:
        package = tomllib.loads((root / "Cargo.toml").read_text(encoding="utf-8"))["package"]
        version = package["version"]
    except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError) as exc:
        raise PackageError(f"cannot read Cargo package version: {exc}") from exc
    if not isinstance(version, str):
        raise PackageError("Cargo package version is not a string")
    return version


def validate_tag(root: Path, tag: str) -> None:
    version = read_project_version(root)
    if not TAG_RE.fullmatch(tag):
        raise PackageError(f"invalid release tag {tag!r}")
    if tag[1:] != version:
        raise PackageError(f"release tag {tag!r} does not match Cargo version {version!r}")


def load_metadata(root: Path, metadata_path: Path | None) -> dict:
    if metadata_path is None:
        with tempfile.NamedTemporaryFile(mode="w+b", suffix=".json") as temporary:
            try:
                subprocess.run(
                    ["cargo", "metadata", "--locked", "--format-version", "1"],
                    cwd=root,
                    check=True,
                    stdout=temporary,
                )
            except (OSError, subprocess.CalledProcessError) as exc:
                raise PackageError("cargo metadata --locked failed") from exc
            temporary.flush()
            temporary.seek(0)
            return json.load(temporary)
    try:
        with metadata_path.open("r", encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, json.JSONDecodeError) as exc:
        raise PackageError(f"cannot read Cargo metadata: {exc}") from exc


def package_graph(metadata: dict, root: Path) -> list[dict]:
    packages = {package.get("id"): package for package in metadata.get("packages", [])}
    root_package = next(
        (
            package
            for package in packages.values()
            if package.get("name") == "ffcompress"
            and Path(package.get("manifest_path", "")).resolve() == (root / "Cargo.toml").resolve()
        ),
        None,
    )
    if root_package is None:
        raise PackageError("Cargo metadata has no ffcompress root package")
    nodes = {node.get("id"): node for node in metadata.get("resolve", {}).get("nodes", [])}
    if not nodes:
        raise PackageError("Cargo metadata has no resolved dependency graph")
    result: list[dict] = []
    visited: set[str] = set()
    pending = [dependency.get("pkg") for dependency in nodes[root_package["id"]].get("deps", [])]
    while pending:
        package_id = pending.pop()
        if not package_id or package_id in visited:
            continue
        visited.add(package_id)
        package = packages.get(package_id)
        if package is None:
            raise PackageError(f"Cargo metadata references missing package {package_id}")
        result.append(package)
        node = nodes.get(package_id)
        if node:
            pending.extend(dependency.get("pkg") for dependency in node.get("deps", []))
    if not result:
        raise PackageError("resolved dependency graph is empty")
    return sorted(result, key=lambda package: (package.get("name", ""), package.get("version", "")))


def license_files(package: dict) -> tuple[Path, ...]:
    manifest = package.get("manifest_path")
    if not manifest:
        raise PackageError(f"dependency {package.get('name', '<unknown>')} has no manifest path")
    package_dir = Path(manifest).parent
    if not package_dir.is_dir():
        raise PackageError(f"dependency source directory is missing: {package_dir}")
    explicit = package.get("license_file")
    files: set[Path] = set()
    if explicit:
        path = package_dir / explicit
        if not path.is_file():
            raise PackageError(f"declared license file is missing for {package.get('name')}: {path}")
        files.add(path)
    for path in package_dir.rglob("*"):
        if not path.is_file():
            continue
        relative_parts = {part.lower() for part in path.relative_to(package_dir).parts[:-1]}
        name = path.name.lower()
        if (
            name.startswith(("license", "licence", "copying", "notice", "unlicense"))
            or relative_parts.intersection({"license", "licenses", "licence", "licences"})
        ):
            files.add(path)
    return tuple(sorted(files))


def supplemental_notice(root: Path, package: dict) -> tuple[str, str] | None:
    manifest_path = root / "third_party_licenses" / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PackageError(f"cannot read supplemental license manifest: {exc}") from exc
    key = f"{package.get('name')}@{package.get('version')}"
    entry = manifest.get(key) if isinstance(manifest, dict) else None
    if (
        not isinstance(entry, dict)
        or not isinstance(entry.get("file"), str)
        or not isinstance(entry.get("source"), str)
    ):
        return None
    path = (root / entry["file"]).resolve()
    if root.resolve() not in path.parents:
        raise PackageError(f"supplemental dependency notice escapes project root for {key}: {path}")
    if not path.is_file():
        raise PackageError(f"supplemental dependency notice is missing for {key}: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise PackageError(f"cannot read supplemental dependency notice {path}: {exc}") from exc
    if not text.strip():
        raise PackageError(f"supplemental dependency notice is empty: {path}")
    return entry["source"], text.rstrip()


def dependency_notice(root: Path, package: dict) -> str:
    name = package.get("name")
    version = package.get("version")
    license_expression = package.get("license")
    source = package.get("source")
    if not all(isinstance(value, str) and value for value in (name, version, license_expression, source)):
        raise PackageError(f"dependency metadata is incomplete for {name or '<unknown>'}")
    files = license_files(package)
    supplemental = supplemental_notice(root, package) if not files else None
    if not files and supplemental is None:
        raise PackageError(
            f"no complete license notice found for {name} {version}; "
            "add its exact notice to third_party_licenses/manifest.json"
        )
    chunks = [
        f"Dependency: {name} {version}",
        f"Source: {source}",
        f"Declared license: {license_expression}",
    ]
    if supplemental:
        source_url, text = supplemental
        chunks.extend((f"\n--- supplemental notice ({source_url}) ---", text))
    for path in files:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise PackageError(f"cannot read dependency notice {path}: {exc}") from exc
        if not text.strip():
            raise PackageError(f"dependency notice is empty: {path}")
        chunks.extend((f"\n--- {path.relative_to(Path(package.get('manifest_path')).parent)} ---", text.rstrip()))
    return "\n".join(chunks)


class _VisibleText(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.parts.append(data)


def rust_notice(sysroot: Path | None) -> str:
    if sysroot is None:
        try:
            sysroot = Path(subprocess.check_output(["rustc", "--print", "sysroot"], text=True).strip())
        except (OSError, subprocess.CalledProcessError) as exc:
            raise PackageError("cannot locate Rust sysroot") from exc
    rust_docs = sysroot / "share" / "doc" / "rust"
    copyright_html = rust_docs / "COPYRIGHT-library.html"
    licenses_dir = rust_docs / "licenses"
    if not copyright_html.is_file():
        raise PackageError(f"Rust standard-library notice is missing: {copyright_html}")
    if not licenses_dir.is_dir():
        raise PackageError(f"Rust license directory is missing: {licenses_dir}")
    license_paths = sorted(path for path in licenses_dir.rglob("*") if path.is_file())
    if not license_paths:
        raise PackageError(f"Rust license directory is empty: {licenses_dir}")
    try:
        html_text = copyright_html.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise PackageError(f"cannot read Rust standard-library notice: {exc}") from exc
    parser = _VisibleText()
    parser.feed(html_text)
    chunks = [
        "Rust standard library",
        f"Source: {copyright_html}",
        " ".join(parser.parts),
        f"\n--- {copyright_html.name} (original HTML) ---",
        html_text.rstrip(),
    ]
    for path in license_paths:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise PackageError(f"cannot read Rust license {path}: {exc}") from exc
        if not text.strip():
            raise PackageError(f"Rust license notice is empty: {path}")
        chunks.extend((f"\n--- {path.relative_to(rust_docs)} ---", text.rstrip()))
    return "\n".join(chunks)


def write_package(root: Path, binary: Path, output: Path, target: str, tag: str, metadata_path: Path | None, sysroot: Path | None) -> None:
    validate_tag(root, tag)
    expected_asset = asset_name(target)
    if binary.is_symlink() or not binary.is_file() or binary.stat().st_size == 0:
        raise PackageError(f"release binary is missing or invalid: {binary}")
    metadata = load_metadata(root, metadata_path)
    dependencies = package_graph(metadata, root)
    first_party = root / "LICENSE"
    if not first_party.is_file() or not first_party.read_text(encoding="utf-8").strip():
        raise PackageError(f"first-party MIT license is missing: {first_party}")
    notices = ["ffcompress third-party notices", f"Release: {tag}", "", "=== First-party MIT license ===", first_party.read_text(encoding="utf-8").rstrip()]
    notices.extend(
        f"\n=== {dependency.get('name')} {dependency.get('version')} ===\n"
        f"{dependency_notice(root, dependency)}"
        for dependency in dependencies
    )
    notices.append(f"\n=== {rust_notice(sysroot)}")
    license_text = "\n".join(notices).rstrip() + "\n"
    output_parent = output.parent
    output_parent.mkdir(parents=True, exist_ok=True)
    if output.exists() or output.is_symlink():
        raise PackageError(f"output directory already exists: {output}")
    with tempfile.TemporaryDirectory(prefix=f".{output.name}.", dir=output_parent) as temporary:
        stage = Path(temporary)
        artifact = stage / expected_asset
        license_path = stage / f"{expected_asset}.LICENSES.txt"
        manifest_path = stage / f"{expected_asset}.sha256"
        shutil.copyfile(binary, artifact)
        if not TARGETS[target]:
            artifact.chmod(binary.stat().st_mode | 0o111)
        license_path.write_text(license_text, encoding="utf-8", newline="\n")
        manifest_path.write_text(
            f"{hashlib.sha256(artifact.read_bytes()).hexdigest()}  {artifact.name}\n"
            f"{hashlib.sha256(license_path.read_bytes()).hexdigest()}  {license_path.name}\n",
            encoding="ascii",
            newline="\n",
        )
        os.replace(stage, output)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--metadata", "--cargo-metadata", type=Path)
    parser.add_argument("--sysroot", type=Path)
    args = parser.parse_args()
    try:
        write_package(
            args.project_root.resolve(),
            args.binary.absolute(),
            args.output.resolve(),
            args.target,
            args.tag,
            args.metadata.resolve() if args.metadata else None,
            args.sysroot.resolve() if args.sysroot else None,
        )
    except PackageError as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
