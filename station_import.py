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
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

from music_search import search_youtube_music
from spotify_audio_match import duration_matches, matching_video_ids, spotify_search_queries
from spotify_catalog import is_spotify_source, spotify_csv_tracks, spotify_tracks


MEDIA = Path("media/radio-local")
IMPORTS = "managed-tracks"
MAX_TRACKS = 1000
YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]+")
IMPORT_FILE = re.compile(r"managed-tracks/[0-9a-f]{32}/[0-9]{3,4}\.m4a")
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
    arguments.extend(["--flat-playlist", "--playlist-end", str(MAX_TRACKS + 1)] if playlist else ["--no-playlist"])
    try:
        entity = json.loads(_tool("yt-dlp", [*arguments, "--", normalized], 160))
    except json.JSONDecodeError as error:
        raise ValueError("YouTube no devolvió la información de las pistas.") from error
    rows = entity.get("entries") if playlist else [entity]
    if not isinstance(rows, list) or not rows:
        raise ValueError("YouTube no mostró pistas disponibles para este enlace.")
    if len(rows) > MAX_TRACKS:
        raise ValueError(f"La playlist de YouTube supera las {MAX_TRACKS} pistas admitidas por emisora.")
    tracks = []
    for row in rows:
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
    tried = set()
    for query in spotify_search_queries(track):
        for search in (search_youtube_music, _youtube_search):
            matches = matching_video_ids(track, search(query))
            candidates = [identifier for identifier in matches if identifier not in tried]
            for identifier in candidates[:4 - len(tried)]:
                tried.add(identifier)
                try:
                    return _download_audio(project, f"https://www.youtube.com/watch?v={identifier}", track, group, index,
                                           check_duration=True)
                except (ValueError, OSError):
                    continue
            if len(tried) >= 4:
                return {"importError": "Se encontraron grabaciones, pero no se pudo descargar un audio válido."}
    failure = ("Se encontraron grabaciones, pero no se pudo descargar un audio válido." if tried
               else "No se encontró una grabación con el título, el intérprete y la duración de la pista.")
    return {"importError": failure}


def _existing_spotify_audio(project, tracks):
    root = (project / MEDIA).resolve()
    known = {}
    for track in tracks:
        source, url = track.get("src"), track.get("externalUrl")
        if not isinstance(source, str) or not IMPORT_FILE.fullmatch(source) or not url:
            continue
        path = root / source
        if path.resolve() == path and path.is_file() and path.stat().st_size:
            known[url] = {"src": source}
            if track.get("durationMs"):
                known[url]["durationMs"] = track["durationMs"]
    return known


def _spotify_playlist_audio(project, tracks, progress, existing_audio=()):
    if len(tracks) > MAX_TRACKS:
        raise ValueError(f"La lista supera las {MAX_TRACKS} pistas admitidas por emisora.")
    results = _existing_spotify_audio(project, existing_audio)
    unique = {track["externalUrl"]: track for track in tracks if track["externalUrl"] not in results}
    missing = [name for name in ("yt-dlp", "ffmpeg", "ffprobe") if not which(name)]
    if unique and missing:
        raise ValueError(f"Instala {', '.join(missing)} para descargar el audio de las playlists.")
    group = uuid4().hex
    total = len(unique)
    if total and progress:
        progress(f"Buscando audio de {total} pistas de Spotify…")
    if total:
        downloaded = 0
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = {pool.submit(_match_spotify_audio, project, track, group, index): url
                    for index, (url, track) in enumerate(unique.items(), 1)}
            for done, job in enumerate(as_completed(jobs), 1):
                result = job.result() or {"importError": "Audio no encontrado."}
                results[jobs[job]] = result
                downloaded += bool(result.get("src"))
                if progress:
                    progress(f"Spotify · {done}/{total} comprobadas · {downloaded} con audio")
    staged = project / MEDIA / IMPORTS / group
    try:
        staged.rmdir()
    except OSError:
        pass
    merged = [{**track, **results.get(track["externalUrl"], {})} for track in tracks]
    for track in merged:
        if track.get("src"):
            track.pop("importError", None)
    return merged


def retry_spotify_audio(project, tracks, *, progress=None):
    return _spotify_playlist_audio(Path(project).resolve(), tracks, progress)


def import_tracks(project, source, *, download_youtube=False, progress=None, existing_audio=()):
    project = Path(project).resolve()
    source = str(source).strip()
    if is_spotify_source(source):
        if progress:
            progress("Leyendo la lista completa de Spotify…")
        return _spotify_playlist_audio(project, spotify_tracks(source), progress, existing_audio)
    if not source.lower().startswith(("https://", "http://")):
        if Path(source).suffix.casefold() == ".csv":
            return _spotify_playlist_audio(project, spotify_csv_tracks(source), progress, existing_audio)
        return _local(project, source)
    url = urlsplit(source)
    if url.scheme != "https" or url.username or url.password or url.port is not None:
        raise ValueError("Usa un enlace HTTPS de Spotify o YouTube.")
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
            track["importError"] = "No se pudo descargar el audio de este vídeo de YouTube."
    return tracks
