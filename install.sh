#!/bin/sh
# Download a verified prebuilt release; source builds are explicitly opt-in.
set -eu

usage() {
    cat <<'HELP'
Usage: sh install.sh [OPTIONS]

  --prefix DIR       Installation root (default: $HOME/.local); executable goes in DIR/bin
  --repository NAME  GitHub OWNER/REPO (default: ShubhanC/ffcompress)
  --version TAG      Release tag such as v0.1.0 (default: latest stable release)
  --binary FILE      Install a trusted local executable instead of downloading
  --from-source      Build this checkout with Cargo instead of downloading
  --base-url URL     Repository-base release mirror (HTTPS, or HTTP loopback only)
  -h, --help         Show this help

Default downloads need curl and sha256sum or shasum, not Rust/Cargo/Python.
All modes require ffmpeg and ffprobe on PATH. Downloads are checked with SHA-256
before execution. Network/integrity failures never fall back to building.
Source builds use Cargo.lock. No sudo, shell-profile changes, or security bypasses.
HELP
}

die() { printf 'install: %s\n' "$*" >&2; exit 1; }
valid_tag() { printf '%s\n' "$1" | LC_ALL=C grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$'; }

prefix=${HOME:?HOME must be set}/.local
repository=ShubhanC/ffcompress
version=latest
binary=
from_source=false
base_url=
script_dir=$(CDPATH='' cd -P -- "$(dirname -- "$0")" && pwd)
while [ "$#" -gt 0 ]; do
    case "$1" in
        --prefix|--repository|--version|--binary|--base-url)
            [ "$#" -ge 2 ] && [ -n "$2" ] || die "$1 requires a value"
            case "$1" in
                --prefix) prefix=$2 ;; --repository) repository=$2 ;;
                --version) version=$2 ;; --binary) binary=$2 ;; --base-url) base_url=$2 ;;
            esac
            shift 2 ;;
        --from-source) from_source=true; shift ;;
        -h|--help) usage; exit 0 ;;
        *) die "unknown argument: $1 (use --help)" ;;
    esac
done
[ -z "$binary" ] || [ "$from_source" = false ] || die "--binary and --from-source are mutually exclusive"
for tool in ffmpeg ffprobe; do
    command -v "$tool" >/dev/null 2>&1 || die "$tool is missing; install FFmpeg and add its bin directory to PATH"
done
if [ -n "$binary" ]; then
    [ -f "$binary" ] || die "binary does not exist: $binary"
elif [ "$from_source" = true ]; then
    command -v cargo >/dev/null 2>&1 || die "Cargo is missing; source builds require Rust from https://rustup.rs"
    [ -f "$script_dir/Cargo.toml" ] || die "--from-source must be run from a source checkout"
else
    command -v curl >/dev/null 2>&1 || die "curl is required to download a prebuilt release"
    if command -v sha256sum >/dev/null 2>&1; then
        hash_tool=sha256sum
    elif command -v shasum >/dev/null 2>&1; then
        hash_tool=shasum
    else
        die "sha256sum or shasum is required for download verification"
    fi
    printf '%s\n' "$repository" | LC_ALL=C grep -Eq '^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+$' || die "repository must be OWNER/REPO"
    case ${repository#*/} in .|..) die "invalid repository name" ;; esac
    [ "$version" = latest ] || valid_tag "$version" || die "version must be a tag such as v0.1.0"
    base_url=${base_url:-https://github.com/$repository}
    base_url=${base_url%/}
    printf '%s\n' "$base_url" | LC_ALL=C grep -Eq '^https?://[^[:space:]@?#\\]+$' || die "invalid release base URL"
    case "$base_url" in
        https://*) protocols='=https' ;;
        http://*)
            authority=${base_url#http://}; authority=${authority%%/*}
            host=${authority%%:*}
            case "$host" in
                localhost|127.0.0.1) protocols='=http,https' ;;
                *) die "HTTP mirrors must use loopback; use HTTPS for remote downloads" ;;
            esac ;;
    esac
    os=$(uname -s)
    machine=$(uname -m)
    case "$machine" in
        x86_64|amd64) arch=x86_64 ;;
        arm64|aarch64) arch=aarch64 ;;
        *) die "unsupported CPU: $machine; use --from-source to build locally" ;;
    esac
    case "$os" in
        Darwin)
            if [ "$arch" = x86_64 ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null || :)" = 1 ]; then
                arch=aarch64
            fi
            target=$arch-apple-darwin ;;
        Linux) target=$arch-unknown-linux-musl ;;
        *) die "unsupported OS: $os; Windows users should use install.ps1" ;;
    esac
fi

bin_dir=$prefix/bin
destination=$bin_dir/ffcompress
[ ! -L "$destination" ] && [ ! -d "$destination" ] || die "refusing to replace a symlink or directory: $destination"
if [ "$from_source" = true ]; then
    cargo install --path "$script_dir" --locked --root "$prefix" --force
else
    mkdir -p -- "$bin_dir"
    stage=$(mktemp -d "$bin_dir/.ffcompress-install.XXXXXX")
    trap 'rm -rf -- "$stage"' 0
    trap 'exit 130' INT
    trap 'exit 143' TERM
    if [ -n "$binary" ]; then
        cp -- "$binary" "$stage/ffcompress"
    else
        download() {
            curl -q --fail --location --silent --show-error --connect-timeout 15 --max-time 120 \
                --max-redirs 5 --proto "$protocols" --proto-redir "$protocols" "$@"
        }
        if [ "$version" = latest ]; then
            release_url=$(download --head --output /dev/null --write-out '%{url_effective}' "$base_url/releases/latest") || \
                die "cannot find a published release; publish one first, or explicitly use --from-source"
            case "$release_url" in
                "$base_url/releases/tag/"*) version=${release_url#"$base_url/releases/tag/"} ;;
                *) die "latest release redirected to an unexpected location" ;;
            esac
            valid_tag "$version" || die "latest release has an unsupported version tag"
        fi
        asset=ffcompress-$target
        release_base=$base_url/releases/download/$version
        printf 'Downloading %s (%s)\n' "$version" "$target"
        for name in "$asset" "$asset.LICENSES.txt" "$asset.sha256"; do
            download --output "$stage/$name" "$release_base/$name" || die "release asset could not be downloaded: $name"
        done
        LC_ALL=C awk -v binary="$asset" -v notices="$asset.LICENSES.txt" '
            { sub(/\r$/, "") }
            NF != 2 || length($1) != 64 || $1 !~ /^[0-9a-fA-F]+$/ { bad = 1 }
            $2 == binary { binaries++ }
            $2 == notices { licenses++ }
            $2 != binary && $2 != notices { bad = 1 }
            END { if (bad || NR != 2 || binaries != 1 || licenses != 1) exit 1 }
        ' "$stage/$asset.sha256" || die "invalid SHA-256 manifest"
        for name in "$asset" "$asset.LICENSES.txt"; do
            expected=$(awk -v name="$name" '{ sub(/\r$/, "") } $2 == name { print tolower($1) }' "$stage/$asset.sha256")
            if [ "$hash_tool" = sha256sum ]; then
                actual=$(sha256sum "$stage/$name" | awk '{ print $1 }')
            else
                actual=$(shasum -a 256 "$stage/$name" | awk '{ print $1 }')
            fi
            [ "$actual" = "$expected" ] || die "SHA-256 mismatch: $name; existing installation was not changed"
        done
        mv -- "$stage/$asset" "$stage/ffcompress"
    fi
    chmod 755 "$stage/ffcompress"
    actual_version=$("$stage/ffcompress" --version) || die "binary cannot run on this machine"
    if [ -z "$binary" ]; then
        [ "$actual_version" = "ffcompress ${version#v}" ] || die "binary version does not match release $version"
        notice_dir=$prefix/share/ffcompress/$version
        notice_file=$notice_dir/THIRD_PARTY_LICENSES.txt
        [ ! -L "$notice_file" ] && [ ! -d "$notice_file" ] || die "refusing to replace a symlink or directory: $notice_file"
        mkdir -p -- "$notice_dir"
        mv -f -- "$stage/$asset.LICENSES.txt" "$notice_file"
    else
        case "$actual_version" in 'ffcompress '[0-9]*) ;; *) die "supplied binary is not ffcompress" ;; esac
    fi
    mv -f -- "$stage/ffcompress" "$destination"
fi

"$destination" --version
bin_dir=$(CDPATH='' cd -P -- "$bin_dir" && pwd)
printf 'Installed: %s/ffcompress\n' "$bin_dir"
case :${PATH-}: in
    *:"$bin_dir":*) printf 'Ready: ffcompress -i a.mp4 --size 15m -o b.mp4\n' ;;
    *) printf 'Add this directory to your shell PATH: %s\n' "$bin_dir" ;;
esac
