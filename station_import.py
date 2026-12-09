"""Import track lists and local audio for the desktop station manager."""

import json
import math
import os
from pathlib import Path
import re
from shutil import which
import subprocess
from urllib.error import URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4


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
        tracks.append({"title": title, "artist": artist, "durationMs": _millis((row.get("duration") or 0) / 1000),
                       "externalUrl": f"https://open.spotify.com/track/{uri[2]}"})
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


def import_tracks(project, source, *, download_youtube=False, progress=None):
    project = Path(project).resolve()
    source = str(source).strip()
    if not source.lower().startswith(("https://", "http://")):
        return _local(project, source)
    url = urlsplit(source)
    if url.scheme != "https" or url.username or url.password or url.port is not None:
        raise ValueError("Usa un enlace HTTPS de Spotify o YouTube.")
    if url.hostname == "open.spotify.com":
        return _spotify(url)
    if url.hostname not in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}:
        raise ValueError("Usa un enlace de Spotify, YouTube o elige archivos locales.")
    tracks = _youtube(url)
    if not download_youtube:
        return tracks
    group = uuid4().hex
    for index, track in enumerate(tracks, 1):
        if progress:
            progress(f"Importando audio de YouTube ({index}/{len(tracks)})…")
        track["src"], target = _target(project, index, group)
        try:
            _tool("yt-dlp", ["--ignore-config", "--no-playlist", "--no-warnings", "-x", "--audio-format", "m4a",
                             "--no-keep-video", "-o", str(target.with_suffix(".%(ext)s")), "--", track["externalUrl"]], 300)
            if not target.is_file():
                raise ValueError("YouTube no creó un archivo de audio.")
            track["durationMs"] = _probe(target)["durationMs"] or track["durationMs"]
        except ValueError:
            discard_tracks(project, [track])
            track.pop("src")
    return tracks
