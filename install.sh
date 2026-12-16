#!/bin/sh
# Install from a checkout, or supply a trusted native executable with --binary.
set -eu

usage() {
    cat <<'HELP'
Usage: sh install.sh [--prefix DIR] [--binary FILE]

  --prefix DIR   Installation root (default: $HOME/.local); executable goes in DIR/bin
  --binary FILE  Install an existing native ffcompress binary instead of building
  -h, --help     Show this help

Without --binary, builds from this checkout with Cargo and Cargo.lock.
Requires Rust only when building. Requires ffmpeg and ffprobe on PATH.
No sudo, runtime downloads, or changes to shell profiles. Existing ffcompress
installations are upgraded; symlinks and directories at the destination are refused.
HELP
}

die() { printf 'install: %s\n' "$*" >&2; exit 1; }

prefix=${HOME:?HOME must be set}/.local
binary=
script_dir=$(CDPATH='' cd -P -- "$(dirname -- "$0")" && pwd)
while [ "$#" -gt 0 ]; do
    case "$1" in
        --prefix|--binary)
            [ "$#" -ge 2 ] && [ -n "$2" ] || die "$1 requires a value"
            case "$1" in --prefix) prefix=$2 ;; --binary) binary=$2 ;; esac
            shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) die "unknown argument: $1 (use --help)" ;;
    esac
done

for tool in ffmpeg ffprobe; do
    command -v "$tool" >/dev/null 2>&1 || die "$tool is missing; install FFmpeg and add its bin directory to PATH"
done
if [ -n "$binary" ]; then
    [ -f "$binary" ] || die "binary does not exist: $binary"
else
    command -v cargo >/dev/null 2>&1 || die "Cargo is missing; install Rust from https://rustup.rs or use --binary FILE"
fi

bin_dir=$prefix/bin
destination=$bin_dir/ffcompress
[ ! -L "$destination" ] && [ ! -d "$destination" ] || die "refusing to replace a symlink or directory: $destination"
if [ -n "$binary" ]; then
    mkdir -p -- "$bin_dir"
    stage=$(mktemp -d "$bin_dir/.ffcompress-install.XXXXXX")
    trap 'rm -rf -- "$stage"' 0
    trap 'exit 130' INT
    trap 'exit 143' TERM
    cp -- "$binary" "$stage/ffcompress"
    chmod 755 "$stage/ffcompress"
    version=$("$stage/ffcompress" --version) || die "binary cannot run on this machine"
    case "$version" in 'ffcompress '[0-9]*) ;; *) die "supplied binary is not ffcompress" ;; esac
    mv -f -- "$stage/ffcompress" "$destination"
else
    cargo install --path "$script_dir" --locked --root "$prefix" --force
fi

"$destination" --version
bin_dir=$(CDPATH='' cd -P -- "$bin_dir" && pwd)
printf 'Installed: %s/ffcompress\n' "$bin_dir"
case :${PATH-}: in
    *:"$bin_dir":*) printf 'Ready: ffcompress -i a.mp4 --size 15m -o b.mp4\n' ;;
    *) printf 'Add this directory to your shell PATH: %s\n' "$bin_dir" ;;
esac
