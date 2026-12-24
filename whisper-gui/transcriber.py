"""Core transcription logic for faster-whisper."""
import os
import re
from pathlib import Path


# --- Constants ---

VALID_MODELS = ["tiny", "base", "small", "medium", "large"]

VALID_AUDIO_FORMATS = [".mp3", ".wav", ".m4a", ".flac", ".ogg", ".wma"]

VALID_VIDEO_FORMATS = [".mp4", ".avi", ".mkv", ".mov", ".webm", ".flv"]

ALL_FORMATS = VALID_AUDIO_FORMATS + VALID_VIDEO_FORMATS

URL_PATTERN = re.compile(
    r'^https?://'  # http:// or https://
    r'(?:(?:[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?\.)+[A-Z]{2,6}\.?|'  # domain...
    r'localhost|'  # localhost...
    r'\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})'  # ...or ip
    r'(?::\d+)?'  # optional port
    r'(?:/?|[/?]\S+)$', re.IGNORECASE
)


# --- Functions ---

def load_model(model_name: str):
    """Load a Whisper model by name.

    Args:
        model_name: One of VALID_MODELS.

    Returns:
        WhisperModel instance.

    Raises:
        ValueError: If model_name is not in VALID_MODELS.
    """
    if model_name not in VALID_MODELS:
        raise ValueError(f"Invalid model: {model_name}. Choose from: {VALID_MODELS}")
    from faster_whisper import WhisperModel
    return WhisperModel(model_name, device="cpu", compute_type="int8")


def validate_url(url: str) -> bool:
    """Check if URL looks valid (http/https).

    Args:
        url: URL string to validate.

    Returns:
        True if valid, False otherwise.
    """
    if not url or not url.strip():
        return False
    return bool(URL_PATTERN.match(url.strip()))


def validate_file(file_path: str) -> bool:
    """Check if file exists and has valid extension.

    Args:
        file_path: Path to file.

    Returns:
        True if valid, False otherwise.
    """
    if not file_path:
        return False
    path = Path(file_path)
    if not path.exists():
        return False
    if path.suffix.lower() not in ALL_FORMATS:
        return False
    return True


def format_time(seconds: float) -> str:
    """Format seconds into HH:MM:SS or MM:SS.

    Args:
        seconds: Time in seconds.

    Returns:
        Formatted time string.
    """
    total = int(seconds)
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def transcribe_file(model, file_path: str, language: str = "ru"):
    """Transcribe a local file. Yields (start, end, text) tuples.

    Args:
        model: Loaded WhisperModel.
        file_path: Path to audio/video file.
        language: Language code (default: "ru").

    Yields:
        Tuples of (start_seconds, end_seconds, text).
    """
    segments, info = model.transcribe(file_path, beam_size=5, language=language)
    for seg in segments:
        yield seg.start, seg.end, seg.text.strip()


def download_audio(url: str, output_dir: str, progress_callback=None) -> str:
    """Download audio from URL using yt-dlp.

    Args:
        url: Video/audio URL.
        output_dir: Directory to save the file.
        progress_callback: Optional callable(percent: float, status: str).

    Returns:
        Path to downloaded MP3 file.

    Raises:
        Exception: If download fails.
    """
    import yt_dlp
    output_path = os.path.join(output_dir, "downloaded_audio.%(ext)s")

    def _hook(d):
        if progress_callback is None:
            return
        if d['status'] == 'downloading':
            total = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
            downloaded = d.get('downloaded_bytes', 0)
            if total > 0:
                percent = downloaded / total * 100
                speed = d.get('speed')
                speed_str = ""
                if speed:
                    if speed > 1024*1024:
                        speed_str = f" ({speed/1024/1024:.1f} MB/s)"
                    else:
                        speed_str = f" ({speed/1024:.0f} KB/s)"
                progress_callback(percent, f"Скачивание: {percent:.0f}%{speed_str}")
            else:
                progress_callback(-1, "Скачивание...")
        elif d['status'] == 'finished':
            progress_callback(100, "Обработка аудио...")

    ydl_opts = {
        'format': 'bestaudio/best',
        'postprocessors': [{
            'key': 'FFmpegExtractAudio',
            'preferredcodec': 'mp3',
            'preferredquality': '192',
        }],
        'outtmpl': output_path,
        'quiet': True,
        'progress_hooks': [_hook],
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        filename = ydl.prepare_filename(info)
        base = os.path.splitext(filename)[0]
        return base + ".mp3"
