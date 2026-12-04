"""Import the two scheduled FU V battles from the official channel."""

from contextlib import contextmanager
from dataclasses import dataclass
import json
import math
import os
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Thread
from time import sleep
from unicodedata import combining, normalize


CHANNEL_ID = "UCFdW6hF7NT_3VuXrKuViVjw"
CHANNEL_VIDEOS = f"https://www.youtube.com/channel/{CHANNEL_ID}/videos"
STATION = "fu-soundz"
MEDIA = "media/radio-local"
POLL_SECONDS = 3600
VIDEO_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{11}")
PROCESS_OPTIONS = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


@dataclass(frozen=True)
class Release:
    number: int
    title: str
    participants: str
    premiere: str

    @property
    def src(self):
        return f"extra-radio/{STATION}/{self.number:02d}.m4a"


RELEASES = (
    Release(49, "FU V CO-ESTELAR - NOCRE vs KRISAN", "NOCRE VS KRISAN", "2026-12-11"),
    Release(50, "FU V ESTELAR - SWEET PAIN vs REPLIK", "SWEET PAIN VS REPLIK", "2026-12-17"),
)


def normalized_title(title):
    text = "".join(char for char in normalize("NFKD", title) if not combining(char))
    # Keep separators between words even when the channel uses typographic dashes.
    return " ".join(re.findall(r"[A-Z0-9]+", text.upper()))


def official_title(entry, release):
    title = normalized_title(entry.get("title") or "")
    first, second = release.participants.split(" VS ")
    return title == normalized_title(release.title) or any(
        title in {f"{pair} {event}", f"{event} {pair}"}
        for pair in (release.participants, f"{second} VS {first}")
        for event in ("FU V", "FU V RENACER")
    )


def pending_index(entries, release):
    positions = [index for index, track in enumerate(entries)
                 if isinstance(track, dict) and track.get("title") == release.title and track.get("premiere") == release.premiere
                 and not track.get("src")]
    return positions[0] if len(positions) == 1 else None


def station_entries(catalog):
    entries = catalog.get(STATION) if isinstance(catalog, dict) else None
    return entries if isinstance(entries, list) else []


def run(command, *, timeout):
    return subprocess.run(command, timeout=timeout, check=True, capture_output=True,
                          stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace", **PROCESS_OPTIONS).stdout


def yt_dlp(*args, timeout=90):
    return run([sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-warnings", "--socket-timeout", "15",
                *args], timeout=timeout)


def discover():
    channel = json.loads(yt_dlp("--flat-playlist", "--dump-single-json", "--", CHANNEL_VIDEOS))
    if channel.get("channel_id") != CHANNEL_ID:
        raise ValueError("El listado de vídeos no coincide con el canal oficial de FU Movement.")
    return channel.get("entries") or []


def ready_video(release, entries):
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        video_id = entry.get("id")
        if not isinstance(video_id, str) or not VIDEO_ID_PATTERN.fullmatch(video_id) or not official_title(entry, release):
            continue
        if entry.get("live_status") in {"is_live", "is_upcoming", "post_live"}:
            continue
        url = f"https://www.youtube.com/watch?v={video_id}"
        try:
            detail = json.loads(yt_dlp("--no-playlist", "--skip-download", "--dump-single-json", "--", url))
        except subprocess.CalledProcessError:
            continue
        length = detail.get("duration") or 0
        if (detail.get("id") == video_id and detail.get("channel_id") == CHANNEL_ID
                and detail.get("availability") == "public" and detail.get("live_status") in {"not_live", "was_live"}
                and isinstance(length, (int, float)) and math.isfinite(length) and length > 0
                and official_title(detail, release)):
            return url, length
    return None


def audio_length(path, url, expected, *, verify_source=False):
    result = json.loads(run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration:format_tags=comment",
                             "-of", "json", str(path)], timeout=30))
    details = result.get("format", {})
    length = float(details.get("duration") or 0)
    if (not math.isfinite(length) or length <= 0 or abs(length - expected) > 4
            or not any(stream.get("codec_type") == "audio" for stream in result.get("streams", []))
            or verify_source and details.get("tags", {}).get("comment") != url):
        raise ValueError("El archivo de audio no coincide con el estreno oficial.")
    return round(length * 1000)


def prepare_audio(destination, release, url, expected):
    if destination.exists():
        # A previous run may have installed the verified file before it could update the manifest.
        return audio_length(destination, url, expected, verify_source=True)

    with TemporaryDirectory(prefix=".fu-premiere-", dir=destination.parent) as temp:
        downloaded = os.path.join(temp, "source.m4a")
        tagged = os.path.join(temp, "track.m4a")
        yt_dlp("--no-playlist", "--no-progress", "--retries", "2", "--fragment-retries", "2",
               "-f", "bestaudio[ext=m4a]/bestaudio", "-x", "--audio-format", "m4a",
               "-o", os.path.join(temp, "source.%(ext)s"), "--", url, timeout=1200)
        run(["ffmpeg", "-v", "error", "-i", downloaded, "-map", "0:a:0", "-c:a", "copy", "-map_metadata", "-1",
             "-movflags", "+faststart", "-metadata", f"title={release.title}", "-metadata", "artist=FU Movement",
             "-metadata", "album=FU V Santiago", "-metadata", f"track={release.number}",
             "-metadata", f"comment={url}", tagged], timeout=120)
        duration = audio_length(tagged, url, expected, verify_source=True)
        os.replace(tagged, destination)
    return duration


@contextmanager
def import_lock(path):
    with path.open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def publish(manifest, release, duration, allowed_files):
    original = manifest.read_bytes()
    catalog = json.loads(original.decode("utf-8-sig"))
    station = station_entries(catalog)
    index = pending_index(station, release)
    if index is None:
        return
    track = {**station[index], "src": release.src, "durationMs": duration}
    del track["premiere"]
    station[index] = track
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=manifest.parent, prefix=".fu-manifest-",
                            suffix=".tmp", delete=False) as staged:
        json.dump(catalog, staged, ensure_ascii=False, indent=2)
        staged.write("\n")
    try:
        # Readers must be able to access the new file as soon as they can read its manifest row.
        allowed_files.add(f"{MEDIA}/{release.src}")
        for attempt in range(3):
            if manifest.read_bytes() != original:
                raise OSError("El catálogo cambió durante la publicación del estreno.")
            try:
                os.replace(staged.name, manifest)
                break
            except PermissionError:
                if attempt == 2:
                    raise
                sleep(0.2)
    finally:
        if os.path.exists(staged.name):
            os.unlink(staged.name)
    print(f"[FU Soundz] Añadido {release.title}.", flush=True)


def import_releases(root, allowed_files):
    media = root / MEDIA
    manifest = media / "manifest.json"
    folder = media / "extra-radio" / STATION
    if not manifest.is_file() or not folder.is_dir():
        return False
    with import_lock(folder / ".premieres.lock"):
        station = station_entries(json.loads(manifest.read_text(encoding="utf-8-sig")))
        releases = [release for release in RELEASES if pending_index(station, release) is not None]
        if not releases:
            return False
        entries = discover()
        for release in releases:
            try:
                video = ready_video(release, entries)
                if not video:
                    continue
                duration = prepare_audio(media / release.src, release, *video)
                publish(manifest, release, duration, allowed_files)
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                print(f"[FU Soundz] Reintentaremos {release.title} ({type(error).__name__}).", flush=True)
        updated = station_entries(json.loads(manifest.read_text(encoding="utf-8-sig")))
        return any(pending_index(updated, release) is not None for release in releases)


def start_fu_release_importer(root, allowed_files):
    def import_until_complete():
        while True:
            try:
                if not import_releases(root, allowed_files):
                    return
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                print(f"[FU Soundz] Reintentaremos la consulta de estrenos ({type(error).__name__}).", flush=True)
            sleep(POLL_SECONDS)

    Thread(target=import_until_complete, name="FU Soundz premieres", daemon=True).start()
