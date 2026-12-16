# ffcompress

Compress a complete video to fit a maximum file size, locally.

```sh
ffcompress -i a.mp4 --size 15m -o b.mp4
```

A native Rust command-line wrapper around FFmpeg. It reads the duration, calculates
an encoding bitrate, runs two-pass encoding, and checks the actual output size.
You do not need to calculate bitrates yourself.

## Installation

### Do I need Rust or Cargo?

**To run a precompiled executable: no.** You only need `ffmpeg` and `ffprobe` on
your `PATH`. Rust, Cargo, and Python are not runtime dependencies.

**To use the default installers from a source checkout: yes.** They currently
build ffcompress from source, even if you only want to use the tool and do not
intend to develop it. This requires a current stable [Rust toolchain](https://rustup.rs/),
which includes Cargo, Rust's build/package tool. Neither is needed after the
executable has been built.

The installers **do not download precompiled releases**. To avoid building, you
must already have a compatible executable and use
[Install an existing binary](#install-an-existing-binary) below.

### Prerequisites

Every installation method requires [FFmpeg](https://ffmpeg.org/download.html),
including the `libx264` encoder, with both `ffmpeg` and `ffprobe` on your `PATH`.
The installers do not install FFmpeg or Rust for you.

### macOS and Linux: build from source

From a downloaded or cloned project directory, build and install for the current
user (requires Rust and Cargo):

```sh
sh ./install.sh
```

The executable is installed to `~/.local/bin/ffcompress`. If that directory is not
already on your `PATH`, add it for the current terminal:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

Put that line in your shell's startup file, such as `~/.zshrc` or `~/.bashrc`, to
keep it available in future terminals. The installer does not edit shell profiles
or require `sudo`.

### Windows: build from source

From PowerShell in the project directory, build and install for the current user
(requires Rust and Cargo):

```powershell
.\install.ps1
```

The executable is installed to
`%LOCALAPPDATA%\Programs\ffcompress\bin\ffcompress.exe`. The installer adds its bin
directory to your user `PATH`; open a new terminal if necessary. Administrator
privileges are not required, and your PowerShell execution policy is not changed.

### Install an existing binary

If you already have a trusted `ffcompress` binary built for your OS and CPU, you
can install it **without Rust or Cargo**. It still needs FFmpeg and ffprobe.
Native binaries are not included in a source checkout.

macOS/Linux:

```sh
sh ./install.sh --binary ./ffcompress
```

Windows:

```powershell
.\install.ps1 -Binary .\ffcompress.exe
```

Existing installations are upgraded. The installers refuse to replace a symlink
or directory at the executable's destination.

### Custom installation directory

`--prefix` / `-Prefix` selects the installation root; the executable goes in its
`bin` subdirectory:

```sh
sh ./install.sh --prefix "$HOME/tools/ffcompress"
```

```powershell
.\install.ps1 -Prefix "$HOME\Tools\ffcompress" -NoPathUpdate
```

Add the custom bin directory to your `PATH` yourself when the installer does not
do so. On Windows, `-NoPathUpdate` disables automatic user `PATH` changes.

Confirm the installation:

```sh
ffcompress --version
```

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

## License

This repository does not currently specify a license.
