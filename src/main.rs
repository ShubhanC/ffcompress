use clap::Parser;
use serde_json::Value;
use std::error::Error;
use std::fs;
use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitCode, Stdio};
use std::sync::{
    Arc,
    atomic::{AtomicBool, Ordering},
};
use std::thread;
use std::time::Duration;
use tempfile::{Builder, NamedTempFile};

const MAX_ATTEMPTS: u32 = 4;
type Result<T, E = Box<dyn Error>> = std::result::Result<T, E>;

#[derive(Parser)]
#[command(
    version,
    about = "Fit a complete local video into a maximum file size using two-pass H.264 encoding.",
    after_help = "Requires ffmpeg (with libx264) and ffprobe on PATH.\nKeeps the first video and first audio track; omits other tracks and subtitles.\nAudio is AAC at 128k unless changed; no forced downmix.\nAlready-fitting MP4s are copied unchanged unless audio options are supplied.\nOriginals and existing output files are never overwritten."
)]
struct Args {
    /// Input video
    #[arg(short, long)]
    input: PathBuf,
    /// Maximum size: 15m = 15,000,000 bytes; 15MiB = 15,728,640 bytes
    #[arg(long, value_parser = parse_size)]
    size: u64,
    /// New output .mp4 file
    #[arg(short, long)]
    output: PathBuf,
    /// Output audio bitrate, e.g. 64k (default: 128k)
    #[arg(long, value_parser = parse_bitrate, conflicts_with = "no_audio")]
    audio_bitrate: Option<u64>,
    /// Omit audio
    #[arg(long)]
    no_audio: bool,
    /// Encoding speed/quality tradeoff
    #[arg(long, default_value = "medium", value_parser = ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"])]
    preset: String,
}

fn parse_size(text: &str) -> Result<u64, String> {
    let text = text.trim().to_ascii_lowercase();
    let split = text
        .find(|c: char| c.is_ascii_alphabetic())
        .unwrap_or(text.len());
    let (amount, unit) = text.split_at(split);
    if !amount
        .trim()
        .chars()
        .all(|c| c.is_ascii_digit() || c == '.')
    {
        return Err("use a size such as 15m, 15MB, 15MiB, or 0.5g".into());
    }
    let multiplier: u64 = match unit {
        "" | "b" => 1,
        "k" | "kb" => 1_000,
        "kib" => 1_024,
        "m" | "mb" => 1_000_000,
        "mib" => 1_048_576,
        "g" | "gb" => 1_000_000_000,
        "gib" => 1_073_741_824,
        _ => return Err("use a size such as 15m, 15MB, 15MiB, or 0.5g".into()),
    };
    let amount: f64 = amount.trim().parse().map_err(|_| "invalid size")?;
    let bytes = amount * multiplier as f64;
    if !bytes.is_finite() || bytes < 1.0 || bytes >= u64::MAX as f64 {
        return Err("size must be a positive, representable number of bytes".into());
    }
    Ok(bytes.floor() as u64)
}

fn parse_bitrate(text: &str) -> Result<u64, String> {
    let text = text.trim().to_ascii_lowercase();
    let (number, multiplier) = text
        .strip_suffix('k')
        .map_or((text.as_str(), 1), |s| (s, 1_000));
    let value = number
        .parse::<u64>()
        .ok()
        .and_then(|v| v.checked_mul(multiplier));
    value
        .filter(|v| *v > 0)
        .ok_or_else(|| "use a positive bitrate such as 128k or 128000".into())
}

fn check_cancelled(cancelled: &AtomicBool) -> Result<()> {
    if cancelled.load(Ordering::Relaxed) {
        return Err(io::Error::new(io::ErrorKind::Interrupted, "cancelled").into());
    }
    Ok(())
}

fn wait_child(child: &mut Child, cancelled: &AtomicBool) -> Result<()> {
    loop {
        if cancelled.load(Ordering::Relaxed) {
            let _ = child.kill();
            let _ = child.wait();
            return check_cancelled(cancelled);
        }
        match child.try_wait() {
            Ok(Some(status)) if status.success() => return Ok(()),
            Ok(Some(status)) => {
                return Err(
                    format!("media tool exited with {status}; see its diagnostics above").into(),
                );
            }
            Ok(None) => thread::sleep(Duration::from_millis(30)),
            Err(error) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(error.into());
            }
        }
    }
}

fn spawn(command: &mut Command) -> Result<Child> {
    command.stdin(Stdio::null());
    command.spawn().map_err(|error| {
        format!(
            "could not launch {:?}: {error}; ensure ffmpeg and ffprobe are on PATH",
            command.get_program()
        )
        .into()
    })
}

struct Media {
    duration: f64,
    video_index: u64,
    audio_index: Option<u64>,
}

fn inspect(source: &Path, cancelled: &AtomicBool) -> Result<Media> {
    let mut child = spawn(
        Command::new("ffprobe")
            .args([
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=index,codec_type,duration:stream_disposition=attached_pic",
                "-of",
                "json",
            ])
            .arg(source)
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit()),
    )?;
    let mut stdout = child
        .stdout
        .take()
        .ok_or("could not capture ffprobe output")?;
    // Drain concurrently so an unusually large stream list cannot fill the pipe and deadlock.
    let reader = thread::spawn(move || {
        let mut bytes = Vec::new();
        stdout.read_to_end(&mut bytes).map(|_| bytes)
    });
    let status = wait_child(&mut child, cancelled);
    let bytes = reader
        .join()
        .map_err(|_| "ffprobe output reader failed")??;
    status?;
    let metadata: Value = serde_json::from_slice(&bytes)?;
    let streams = metadata["streams"]
        .as_array()
        .ok_or("input has no media streams")?;
    let video = streams
        .iter()
        .find(|s| {
            s["codec_type"] == "video"
                && s["disposition"]["attached_pic"].as_u64().unwrap_or(0) == 0
        })
        .ok_or("input has no video stream (cover art does not count)")?;
    let audio = streams.iter().find(|s| s["codec_type"] == "audio");
    let duration = [Some(&metadata["format"]), Some(video), audio]
        .into_iter()
        .flatten()
        .filter_map(|item| item["duration"].as_str()?.parse::<f64>().ok())
        .filter(|duration| duration.is_finite() && *duration > 0.0)
        .reduce(f64::max)
        .ok_or("cannot determine a finite, positive video duration")?;
    Ok(Media {
        duration,
        video_index: video["index"].as_u64().ok_or("video has no stream index")?,
        audio_index: audio.and_then(|s| s["index"].as_u64()),
    })
}

fn common_command(source: &Path, media: &Media, args: &Args, bitrate: u64, log: &Path) -> Command {
    let mut command = Command::new("ffmpeg");
    command
        .args([
            "-hide_banner",
            "-loglevel",
            "error",
            "-stats",
            "-nostdin",
            "-y",
            "-i",
        ])
        .arg(source)
        .args([
            "-map",
            &format!("0:{}", media.video_index),
            "-c:v",
            "libx264",
            "-preset",
            &args.preset,
            "-b:v",
            &bitrate.to_string(),
            // Keep odd-sized inputs intact by padding at most one pixel per dimension.
            "-vf",
            "pad=ceil(iw/2)*2:ceil(ih/2)*2",
            "-passlogfile",
        ])
        .arg(log)
        .stdout(Stdio::null())
        .stderr(Stdio::inherit());
    command
}

fn encode(
    source: &Path,
    media: &Media,
    args: &Args,
    candidate: &Path,
    log: &Path,
    cancelled: &AtomicBool,
) -> Result<()> {
    let audio_index = media.audio_index.filter(|_| !args.no_audio);
    let audio_bps = audio_index.map_or(0, |_| args.audio_bitrate.unwrap_or(128_000));
    let total_bps = args.size as f64 * 8.0 * 0.97 / media.duration;
    let mut video_bps = (total_bps - audio_bps as f64).max(0.0) as u64;
    for attempt in 1..=MAX_ATTEMPTS {
        check_cancelled(cancelled)?;
        if video_bps < 1_000 {
            return Err("Size budget is too small for this duration/audio bitrate. Use a larger --size, lower --audio-bitrate, or --no-audio.".into());
        }
        eprintln!(
            "Attempt {attempt}/{MAX_ATTEMPTS}: {:.2}s; video {:.1} kb/s; audio {:.1} kb/s.",
            media.duration,
            video_bps as f64 / 1000.0,
            audio_bps as f64 / 1000.0
        );
        let mut first = common_command(source, media, args, video_bps, log);
        first.args(["-pass", "1", "-an", "-f", "null", "-"]);
        eprintln!("Pass 1: analyzing...");
        wait_child(&mut spawn(&mut first)?, cancelled)?;
        check_cancelled(cancelled)?;
        let mut second = common_command(source, media, args, video_bps, log);
        second.args(["-pass", "2"]);
        if let Some(index) = audio_index {
            second.args([
                "-map",
                &format!("0:{index}"),
                "-c:a",
                "aac",
                "-b:a",
                &audio_bps.to_string(),
            ]);
        } else {
            second.arg("-an");
        }
        second
            .args(["-movflags", "+faststart", "-f", "mp4"])
            .arg(candidate);
        eprintln!("Pass 2: encoding...");
        wait_child(&mut spawn(&mut second)?, cancelled)?;
        let actual = fs::metadata(candidate)?.len();
        if actual == 0 {
            return Err("encoder produced an empty output".into());
        }
        if actual <= args.size {
            return Ok(());
        }
        eprintln!(
            "Output was {actual} bytes, above the {}-byte limit.",
            args.size
        );
        // Correct the measured total bitrate, accounting for the fixed audio budget.
        let corrected = ((video_bps as f64 + audio_bps as f64) * args.size as f64 * 0.95
            / actual as f64
            - audio_bps as f64)
            .max(0.0) as u64;
        video_bps = video_bps.saturating_sub(1_000).min(corrected);
    }
    Err("could not meet the size limit after four attempts; no output saved".into())
}

fn is_mp4(path: &Path) -> bool {
    path.extension()
        .and_then(|extension| extension.to_str())
        .is_some_and(|extension| extension.eq_ignore_ascii_case("mp4"))
}

fn compress(args: &Args, cancelled: &AtomicBool) -> Result<()> {
    let source = args.input.canonicalize()?;
    let destination = std::path::absolute(&args.output)?;
    if destination.canonicalize().is_ok_and(|path| path == source) {
        return Err("input and output must be different files".into());
    }
    if !source.is_file() {
        return Err("input must be a local file".into());
    }
    match fs::symlink_metadata(&destination) {
        Ok(_) => return Err(format!("output already exists: {}", destination.display()).into()),
        Err(error) if error.kind() == io::ErrorKind::NotFound => {}
        Err(error) => return Err(error.into()),
    }
    if !is_mp4(&destination) {
        return Err("output must end in .mp4; this wrapper produces H.264/AAC MP4".into());
    }
    let parent = destination
        .parent()
        .ok_or("output needs a parent directory")?;
    if !parent.is_dir() {
        return Err(format!("output directory does not exist: {}", parent.display()).into());
    }
    check_cancelled(cancelled)?;
    let media = inspect(&source, cancelled)?;
    let work = Builder::new().prefix(".ffcompress-").tempdir_in(parent)?;
    let candidate = NamedTempFile::new_in(work.path())?;
    if is_mp4(&source)
        && fs::metadata(&source)?.len() <= args.size
        && !args.no_audio
        && args.audio_bitrate.is_none()
    {
        eprintln!("Input already fits; copying unchanged.");
        fs::copy(&source, candidate.path())?;
    } else {
        encode(
            &source,
            &media,
            args,
            candidate.path(),
            &work.path().join("pass"),
            cancelled,
        )?;
    }
    check_cancelled(cancelled)?;
    let size = fs::metadata(candidate.path())?.len();
    if size == 0 || size > args.size {
        return Err("output failed size verification; no output saved".into());
    }
    // No exists-then-rename race: publication itself must refuse an existing destination.
    candidate.persist_noclobber(&destination)?;
    println!(
        "Saved {} ({size} bytes; limit {} bytes).",
        destination.display(),
        args.size
    );
    Ok(())
}

fn main() -> ExitCode {
    let args = Args::parse();
    let cancelled = Arc::new(AtomicBool::new(false));
    let flag = Arc::clone(&cancelled);
    if let Err(error) = ctrlc::set_handler(move || flag.store(true, Ordering::Relaxed)) {
        eprintln!("ffcompress: could not install cancellation handler: {error}");
        return ExitCode::FAILURE;
    }
    match compress(&args, &cancelled) {
        Ok(()) => ExitCode::SUCCESS,
        Err(_) if cancelled.load(Ordering::Relaxed) => {
            eprintln!("Cancelled.");
            ExitCode::from(130)
        }
        Err(error) => {
            eprintln!("ffcompress: {error}");
            ExitCode::FAILURE
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn size_units_are_bytes_not_bitrates() {
        for (text, expected) in [
            ("15m", 15_000_000),
            ("15MB", 15_000_000),
            ("15MiB", 15_728_640),
            ("0.5g", 500_000_000),
            ("2000", 2000),
        ] {
            assert_eq!(parse_size(text).unwrap(), expected, "{text}");
        }
        for text in [
            "0",
            "-1m",
            "nan",
            "inf",
            "15oops",
            "15mb trailing",
            "1e3",
            "1.2.3m",
        ] {
            assert!(parse_size(text).is_err(), "{text}");
        }
    }

    #[test]
    fn audio_bitrate_rejects_invalid_and_overflowing_values() {
        assert_eq!(parse_bitrate("128k").unwrap(), 128_000);
        assert_eq!(parse_bitrate("32000").unwrap(), 32_000);
        for text in ["0", "-32k", "nan", "64m", "18446744073709551615k"] {
            assert!(parse_bitrate(text).is_err(), "{text}");
        }
    }
}
