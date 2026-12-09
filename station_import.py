"""Import track lists and local audio for the desktop station manager."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import math
import os
from pathlib import Path
import re
from shutil import which
import subprocess
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from music_search import search_youtube_music
from spotify_audio_match import duration_matches, matching_video_ids


MEDIA = Path("media/radio-local")
IMPORTS = "managed-tracks"
MAX_TRACKS = 500
SPOTIFY_ID = re.compile(r"[A-Za-z0-9]{22}")
YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]+")
IMPORT_FILE = re.compile(r"managed-tracks/[0-9a-f]{32}/[0-9]{3}\.m4a")
NEXT_DATA = re.compile(r'<script\b[^>]*\bid="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
AUDIO_EXTENSIONS = {".m4a", ".opus", ".mp3", ".wav", ".flac", ".aac", ".ogg", ".wma", ".aiff", ".aif", ".webm"}


def _tool(name, arguments, timeout):
    executable = which(name)
    if not executable:
        raise ValueError(f"Instala {name} para importar este origen.")
    try:
        return subprocess.run([executable, *arguments], check=True, capture_output=True, timeout=timeout,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (subprocess.CalledProcessError, OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(f"{name} no pudo importar el contenido. Comprueba que está disponible y vuelve a intentarlo.") from error


def _millis(seconds):
    try:
        value = float(seconds)
    except (ValueError, TypeError):
        return 0
    return round(max(0, value) * 1000) if math.isfinite(value) else 0


def _spotify(url):
    parts = url.path.strip("/").split("/")
    if len(parts) != 2 and len(parts) == 3 and parts[0].startswith("intl-"):
        parts = parts[1:]
    if len(parts) != 2 or parts[0] not in {"playlist", "track", "album"} or not SPOTIFY_ID.fullmatch(parts[1]):
        raise ValueError("Usa un enlace de una canción, álbum o playlist pública de Spotify.")
    kind, identifier = parts
    page = f"https://open.spotify.com/embed/{kind}/{identifier}"
    try:
        with urlopen(Request(page, headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as response:
            markup = response.read(8 * 1024 * 1024).decode("utf-8")
        match = NEXT_DATA.search(markup)
        entity = json.loads(match[1])["props"]["pageProps"]["state"]["data"]["entity"] if match else {}
    except (URLError, OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError("Spotify no devolvió la lista. Comprueba que el contenido es público.") from error
    rows = [entity] if kind == "track" else entity.get("trackList", [])
    tracks = []
    for row in rows[:MAX_TRACKS]:
        uri = row.get("uri", "").split(":")
        title = row.get("title") or row.get("name")
        if len(uri) != 3 or uri[:2] != ["spotify", "track"] or not SPOTIFY_ID.fullmatch(uri[2]) or not title:
            continue
        artist = row.get("subtitle") or ", ".join(item["name"] for item in row.get("artists", []) if item.get("name"))
        track = {"title": title, "artist": artist, "durationMs": _millis((row.get("duration") or 0) / 1000),
                 "externalUrl": f"https://open.spotify.com/track/{uri[2]}"}
        if isinstance(row.get("isExplicit"), bool):
            track["explicit"] = row["isExplicit"]
        tracks.append(track)
    if not tracks:
        raise ValueError("Spotify no mostró canciones para este enlace. Comprueba que el contenido es público.")
    return tracks


def _youtube_url(url):
    parts = url.path.strip("/").split("/")
    query = parse_qs(url.query)
    if url.hostname == "youtu.be":
        kind, identifier = "v", parts[0]
    elif parts[0] == "playlist":
        kind, identifier = "list", query.get("list", [""])[0]
    elif parts[0] == "watch":
        kind, identifier = "v", query.get("v", [""])[0]
    elif len(parts) == 2 and parts[0] in {"live", "shorts", "embed"}:
        kind, identifier = "v", parts[1]
    else:
        raise ValueError("Usa un enlace de un vídeo o una playlist de YouTube.")
    if not YOUTUBE_ID.fullmatch(identifier) or (kind == "v" and len(identifier) != 11):
        raise ValueError("El enlace de YouTube no es válido.")
    return f"https://www.youtube.com/{'playlist' if kind == 'list' else 'watch'}?{urlencode({kind: identifier})}", kind == "list"


def _youtube(url):
    normalized, playlist = _youtube_url(url)
    arguments = ["--ignore-config", "--dump-single-json", "--skip-download", "--no-warnings"]
    arguments.extend(["--flat-playlist", "--playlist-end", str(MAX_TRACKS)] if playlist else ["--no-playlist"])
    try:
        entity = json.loads(_tool("yt-dlp", [*arguments, "--", normalized], 160))
    except json.JSONDecodeError as error:
        raise ValueError("YouTube no devolvió la información de las pistas.") from error
    tracks = []
    for row in (entity.get("entries") or [entity]):
        if not row:
            continue
        identifier, title = row.get("id", ""), row.get("track") or row.get("title")
        if not title or len(identifier) != 11 or not YOUTUBE_ID.fullmatch(identifier):
            continue
        tracks.append({"title": title, "artist": row.get("artist") or row.get("uploader") or row.get("channel") or "",
                       "durationMs": _millis(row.get("duration")),
                       "externalUrl": f"https://www.youtube.com/watch?v={identifier}"})
    if not tracks:
        raise ValueError("YouTube no mostró pistas disponibles para este enlace.")
    return tracks


def _probe(path):
    result = json.loads(_tool("ffprobe", ["-v", "error", "-show_format", "-of", "json", str(path)], 30))
    data = result.get("format", {})
    tags = {key.lower(): value for key, value in data.get("tags", {}).items()}
    return {"title": tags.get("title") or path.stem, "artist": tags.get("artist") or "",
            "durationMs": _millis(data.get("duration"))}


def _target(project, number=1, group=None):
    relative = Path(IMPORTS) / (group or uuid4().hex) / f"{number:03d}.m4a"
    target = project / MEDIA / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    return relative.as_posix(), target


def discard_tracks(project, tracks):
    root = (Path(project) / MEDIA).resolve()
    for track in tracks:
        source = track.get("src", "")
        if not IMPORT_FILE.fullmatch(source):
            continue
        path = root / source
        if path.resolve().is_relative_to(root):
            path.unlink(missing_ok=True)
            try:
                path.parent.rmdir()
            except OSError:
                pass


def _local(project, source):
    path = Path(source).expanduser().resolve()
    if not path.is_file() or path.suffix.casefold() not in AUDIO_EXTENSIONS:
        raise ValueError("Selecciona un archivo de audio compatible.")
    track = _probe(path)
    track["src"], target = _target(project)
    try:
        _tool("ffmpeg", ["-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0", "-c:a", "aac", "-b:a", "192k",
                         "-movflags", "+faststart", str(target)], 900)
    except ValueError:
        discard_tracks(project, [track])
        raise
    return [track]


def _download_audio(project, video_url, track, group, index, *, check_duration=False):
    relative, target = _target(project, index, group)
    with TemporaryDirectory(dir=target.parent, prefix="download-") as temporary:
        output = Path(temporary) / "audio.m4a"
        _tool("yt-dlp", ["--ignore-config", "--no-playlist", "--no-warnings", "--format", "bestaudio/best",
                         "--retries", "2", "--socket-timeout", "15", "-x", "--audio-format", "m4a",
                         "--no-keep-video", "-o", str(output.with_suffix(".%(ext)s")), "--", video_url], 240)
        if not output.is_file():
            raise ValueError("YouTube no creó un archivo de audio.")
        duration = _probe(output)["durationMs"]
        if not duration:
            raise ValueError("El archivo de audio no se pudo leer.")
        if check_duration and not duration_matches(track, duration):
            raise ValueError("La grabación descargada tiene otra duración.")
        os.replace(output, target)
    return {"src": relative, "durationMs": duration}


def _youtube_search(query):
    try:
        response = json.loads(_tool("yt-dlp", ["--ignore-config", "--dump-single-json", "--skip-download",
                                             "--no-warnings", "--flat-playlist", "--socket-timeout", "12",
                                             "--retries", "2", "--", f"ytsearch8:{query}"], 55))
    except (ValueError, OSError):
        return []
    entries = response.get("entries") if isinstance(response, dict) else None
    return entries if isinstance(entries, list) else []


def _match_spotify_audio(project, track, group, index):
    query = f"{track['title']} {track['artist']}"
    tried = set()
    for search in (search_youtube_music, _youtube_search):
        candidates = [identifier for identifier in matching_video_ids(track, search(query)) if identifier not in tried]
        for identifier in candidates[:2]:
            tried.add(identifier)
            try:
                return _download_audio(project, f"https://www.youtube.com/watch?v={identifier}", track, group, index,
                                       check_duration=True)
            except (ValueError, OSError):
                continue
    return None


def _spotify_playlist_audio(project, tracks, progress):
    missing = [name for name in ("yt-dlp", "ffmpeg", "ffprobe") if not which(name)]
    if missing:
        raise ValueError(f"Instala {', '.join(missing)} para descargar el audio de las playlists.")
    unique = {track["externalUrl"]: track for track in tracks}
    results = {}
    group = uuid4().hex
    total = len(unique)
    if progress:
        progress(f"Buscando audio de {total} pistas de Spotify…")
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {pool.submit(_match_spotify_audio, project, track, group, index): url
                for index, (url, track) in enumerate(unique.items(), 1)}
        for done, job in enumerate(as_completed(jobs), 1):
            if audio := job.result():
                results[jobs[job]] = audio
            if progress:
                progress(f"Spotify · {done}/{total} comprobadas · {len(results)} con audio")
    return [{**track, **results.get(track["externalUrl"], {})} for track in tracks]


def import_tracks(project, source, *, download_youtube=False, progress=None):
    project = Path(project).resolve()
    source = str(source).strip()
    if not source.lower().startswith(("https://", "http://")):
        return _local(project, source)
    url = urlsplit(source)
    if url.scheme != "https" or url.username or url.password or url.port is not None:
        raise ValueError("Usa un enlace HTTPS de Spotify o YouTube.")
    if url.hostname == "open.spotify.com":
        return _spotify_playlist_audio(project, _spotify(url), progress)
    if url.hostname not in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}:
        raise ValueError("Usa un enlace de Spotify, YouTube o elige archivos locales.")
    tracks = _youtube(url)
    if not download_youtube:
        return tracks
    group = uuid4().hex
    for index, track in enumerate(tracks, 1):
        if progress:
            progress(f"Importando audio de YouTube ({index}/{len(tracks)})…")
        try:
            track.update(_download_audio(project, track["externalUrl"], track, group, index))
        except (ValueError, OSError):
            continue
    return tracks
