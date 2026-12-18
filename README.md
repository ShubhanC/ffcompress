# ffcompress

Compress a complete video to fit a maximum file size, locally.

```sh
ffcompress -i a.mp4 --size 15m -o b.mp4
```

A native Rust command-line wrapper around FFmpeg. It reads the duration, calculates
an encoding bitrate, runs two-pass encoding, and checks the actual output size.
You do not need to calculate bitrates yourself.

## Installation

**Normal users do not need Rust, Cargo, or Python.** The installers download the
prebuilt executable for your OS and CPU, verify SHA-256 checksums, and install it
for your user account.

You still need [FFmpeg](https://ffmpeg.org/download.html), including the `libx264`
encoder, with both `ffmpeg` and `ffprobe` on your `PATH`. FFmpeg is not bundled or
installed automatically.

Prebuilt installation requires a published GitHub Release. Before publishing the
first release, use [Build from source](#build-from-source) instead.

### macOS and Linux

Download the installer from the release, then run it:

```sh
curl -fL -o install.sh https://github.com/ShubhanC/ffcompress/releases/latest/download/install.sh
sh ./install.sh
```

From an existing checkout, just run `sh ./install.sh`. Downloads require `curl`
and either `sha256sum` or `shasum`, not a compiler.

The executable is installed to `~/.local/bin/ffcompress`. If that directory is not
already on your `PATH`, add it for the current terminal:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

Put that line in your shell's startup file, such as `~/.zshrc` or `~/.bashrc`, to
keep it available in future terminals. The installer does not edit shell profiles
or require `sudo`.

### Windows

From PowerShell:

```powershell
Invoke-WebRequest -Uri https://github.com/ShubhanC/ffcompress/releases/latest/download/install.ps1 -OutFile install.ps1
.\install.ps1
```

From an existing checkout, just run `.\install.ps1`.

The executable is installed to
`%LOCALAPPDATA%\Programs\ffcompress\bin\ffcompress.exe`. The installer adds its bin
directory to your user `PATH`; open a new terminal if necessary. Administrator
privileges are not required, and your PowerShell execution policy is not changed.

### Available prebuilt targets

| OS | CPUs |
| --- | --- |
| macOS | Intel x64, Apple Silicon ARM64 |
| Linux | x64, ARM64; musl builds |
| Windows | x64, ARM64; MSVC builds |

Unsupported platforms fail with an explanation rather than silently building from
source. You can explicitly opt into a source build where your Rust toolchain
supports the platform.

### Pin a release or choose an installation directory

The default is the latest stable release. To install a particular version into a
custom prefix:

```sh
sh ./install.sh --version v0.1.0 --prefix "$HOME/tools/ffcompress"
```

```powershell
.\install.ps1 -Version v0.1.0 -Prefix "$HOME\Tools\ffcompress" -NoPathUpdate
```

The executable goes in the prefix's `bin` subdirectory. Add that directory to
your `PATH` yourself when needed. On Windows, `-NoPathUpdate` disables automatic
user `PATH` changes.

Forks can select a different GitHub repository with `--repository OWNER/REPO` or
`-Repository OWNER/REPO`. `--base-url` / `-BaseUrl` selects a trusted release mirror;
remote mirrors must use HTTPS. HTTP is accepted only for an explicitly selected
loopback mirror.

### Build from source

This is optional and requires a current stable [Rust toolchain](https://rustup.rs/),
including Cargo. From a source checkout:

```sh
sh ./install.sh --from-source
```

```powershell
.\install.ps1 -FromSource
```

Cargo is Rust's build/package tool. Neither Rust nor Cargo is needed to run the
resulting executable. Failed downloads do not fall back to compilation.

### Install an existing binary

For a trusted executable already built for your OS and CPU:

```sh
sh ./install.sh --binary ./ffcompress
```

```powershell
.\install.ps1 -Binary .\ffcompress.exe
```

This local-file mode also needs no Rust or Cargo. It does not verify a downloaded
release manifest; you are responsible for trusting the supplied file.

Confirm the installation:

```sh
ffcompress --version
```

### Download verification

Each release binary has a SHA-256 manifest covering both the executable and its
license notices. The installer resolves a release tag once, downloads all files
from that tag, and checks both hashes **before running the binary**. An invalid
manifest, bad hash, missing file, or unexpected binary version aborts installation
without replacing the existing executable.

Downloaded license notices are installed under
`PREFIX/share/ffcompress/TAG/THIRD_PARTY_LICENSES.txt`. Existing installations are
upgraded; symlink or directory destinations are refused.

Checksums detect corruption or changes relative to the manifest. They are not an
independent publisher signature: installation still trusts the GitHub repository
(or your chosen mirror) and HTTPS.

## Usage examples

Use a binary-unit size limit:

```sh
ffcompress -i a.mp4 --size 15MiB -o b-binary.mp4
```

Reduce the audio bitrate to leave more room for video:

```sh
ffcompress -i a.mp4 --size 5m --audio-bitrate 64k -o b-small.mp4
```

Remove audio:

```sh
ffcompress -i a.mp4 --size 15m --no-audio -o b-silent.mp4
```

Choose slower encoding for a different speed/quality tradeoff:

```sh
ffcompress -i a.mp4 --size 15m --preset slow -o b-slow.mp4
```

Quote filenames containing spaces:

```sh
ffcompress -i "screen recording.mp4" --size 10m -o "screen recording-small.mp4"
```

See all options and available presets:

```sh
ffcompress --help
```

### Size units

Sizes are **bytes**, not bits. Suffixes are case-insensitive, and fractional sizes
such as `0.5g` are accepted.

| Size | Maximum bytes |
| --- | ---: |
| `15m` or `15MB` | 15,000,000 |
| `15MiB` | 15,728,640 |

`k`/`KB`, `m`/`MB`, and `g`/`GB` use decimal units. `KiB`, `MiB`, and `GiB` use
binary units. A number without a suffix is interpreted as bytes.

Audio bitrates use **bits per second**: `--audio-bitrate 64k` means 64,000 bits/s.

## Behavior and limitations

- **The size is a maximum, not an exact output size.** An output may be smaller.
  The full video is encoded, rather than cut off when it reaches the byte limit.
- **Up to four encoding attempts.** If an output exceeds the limit, ffcompress
  adjusts the bitrate and tries again from the original input. If it cannot meet
  the limit, it exits with an error instead of saving an oversized output.
- **Originals and existing output files are never overwritten.** Choose a new
  output filename. The output directory must already exist.
- **Re-encoding is lossy.** Output is MP4 with H.264 video and, when present, AAC
  audio. Defaults are the `medium` encoding preset and `128k` audio; there is no
  forced audio downmix. Only the first non-cover-art video and first audio track
  are kept when re-encoding. Subtitles and other tracks are omitted.
- **Already-fitting MP4s are copied unchanged** when neither `--audio-bitrate`
  nor `--no-audio` is supplied. This preserves their original codecs, tracks, and
  metadata. Selecting a preset alone does not force re-encoding.
- **Very small budgets can be impossible.** Use a larger limit, lower the audio
  bitrate, or omit audio. Smaller budgets can substantially reduce visual quality.

Compression runs locally. FFmpeg and ffprobe are separate dependencies, not
bundled inside the executable.

## Publishing releases

The release workflow builds native binaries for all six targets above. It
packages the first-party license, dependency and Rust standard-library notices,
and SHA-256 manifests. A release becomes public only after every target succeeds.

Edit `RELEASE_NOTES.md` before releasing; the workflow uses that file as the
release description. With `git` and an authenticated GitHub CLI (`gh auth login`)
on `main`, run:

```sh
./scripts/release.sh
```

The script derives the tag from `package.version` in `Cargo.toml`, shows any
uncommitted changes, asks for confirmation, commits them as `Release v0.1.0`,
pushes `main` and the tag atomically, and follows the release workflow run.
Use `--yes` to skip the confirmation prompt or `--no-watch` to stop after pushing.

The equivalent manual steps for version `0.1.0` are:

```sh
git add -A
git commit -m "Release v0.1.0"
git tag -a v0.1.0 -m "ffcompress v0.1.0"
git push --atomic origin main refs/tags/v0.1.0
```

Pushing the tag starts the workflow automatically. To trigger it manually after
the tag exists, use `gh workflow run release.yml --ref main -f tag=v0.1.0`.
Follow it with `gh run list --workflow=release.yml` and `gh run watch RUN_ID`.
Creating a GitHub Release with `gh release create` does not build binaries;
publish through the workflow instead.

GitHub Actions publishes the binaries, notices, manifests, both installers, and
the MIT license. Download installers become usable once that release is published.
The workflow creates a draft, verifies all assets, and then publishes it; an
existing draft is replaced if you rerun the workflow. A published release is not
overwritten, so publish a new version for changes to an already published release.

## License

[MIT](LICENSE), copyright 2026 ShubhanC.

Dependencies retain their own licenses; their notices accompany prebuilt releases.
FFmpeg and ffprobe are separate programs with their own licenses and are not
redistributed by this project.
