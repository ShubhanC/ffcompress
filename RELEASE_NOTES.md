# ffcompress v0.1.0

First release of **ffcompress**, a native command-line wrapper for FFmpeg that compresses a complete video to fit a maximum file size.

It calculates a video bitrate from the duration and target size, runs two-pass H.264 encoding with AAC audio, verifies the resulting file size, and retries automatically if the output is oversized.

## Highlights

- Prebuilt executables for macOS, Linux, and Windows on x64 and ARM64.
- Two-pass H.264/AAC MP4 output.
- Size limits in decimal or binary units.
- Never overwrites originals or existing output files.
- SHA-256 checksums and third-party license notices for every platform binary.
- Compression runs locally; files are not uploaded anywhere.

## Installation

Requires **FFmpeg** (with the `libx264` encoder) and **ffprobe** on your `PATH`. FFmpeg is not bundled. Rust, Cargo, and Python are not required for prebuilt installations.

### macOS / Linux

```sh
curl -fL -o install.sh https://github.com/ShubhanC/ffcompress/releases/latest/download/install.sh
sh ./install.sh
```

The executable is installed to `~/.local/bin/ffcompress`. Add that directory to `PATH` if it is not already there.

### Windows

From PowerShell:

```powershell
Invoke-WebRequest -Uri https://github.com/ShubhanC/ffcompress/releases/latest/download/install.ps1 -OutFile install.ps1
.\install.ps1
```

The executable is installed under `%LOCALAPPDATA%\Programs\ffcompress\bin`, and its directory is added to your user `PATH`.

## Quick start

```sh
ffcompress -i input.mp4 --size 15m -o output.mp4
```

- `15m` / `15MB` means **15,000,000 bytes maximum**.
- Use `15MiB` for binary units (15,728,640 bytes).
- Adjust audio with `--audio-bitrate 64k` or omit it with `--no-audio`.
- Choose encoding speed with `--preset slow` (default: `medium`).

Run `ffcompress --help` for all options.

## Notes and limitations

- The size is a maximum, not an exact output size; the output may be smaller.
- Re-encoding is lossy. Output is H.264 video with AAC audio when an audio track is present.
- When re-encoding, only the first non-cover-art video track and first audio track are kept; subtitles and other tracks are omitted.
- An MP4 that already fits is copied unchanged unless `--audio-bitrate` or `--no-audio` is supplied.
- Building from source is optional and requires Rust and Cargo: use `sh ./install.sh --from-source` or `.\install.ps1 -FromSource`.

## Verification and license

Each platform asset includes a `.LICENSES.txt` notice and a `.sha256` manifest. The installer verifies both hashes before running the binary; checksums protect against corrupted or altered downloads relative to the manifest, not against a compromised release account.

Released under the [MIT License](https://github.com/ShubhanC/ffcompress/blob/v0.1.0/LICENSE). Dependency notices are included with prebuilt releases. FFmpeg and ffprobe remain separate dependencies under their own licenses.
