"""Publish a locally administered station and register its public cover and private audio."""

from contextlib import closing, contextmanager
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
import sqlite3
from tempfile import NamedTemporaryFile
from time import time_ns
from unicodedata import normalize
from urllib.parse import urlsplit


MEDIA_DIRECTORY = "media/radio-local"
COVER_DIRECTORY = "assets/covers"
ORIGINAL_DIRECTORY = "media/logos/png"
SECTIONS = {"radio", "extra", "demand"}
TRACK_PATH = re.compile(r"managed-tracks/[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+\.(?:m4a|opus)")
PROVIDER_HOSTS = {"open.spotify.com", "www.youtube.com", "youtube.com", "music.youtube.com", "youtu.be"}
LAST_BUILTIN_COVER = 35
MAX_TRACKS = 1000


def station_text(value, label, limit, *, empty=False):
    if not isinstance(value, str):
        raise ValueError(f"{label} no válido.")
    value = " ".join(value.split())
    if (not value and not empty) or len(value) > limit or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError(f"{label} no válido.")
    return value


def provider_url(value):
    if not isinstance(value, str) or len(value) > 1024 or any(char.isspace() for char in value):
        raise ValueError("El enlace de la pista no es válido.")
    url = urlsplit(value)
    if url.scheme != "https" or url.netloc.casefold() not in PROVIDER_HOSTS or url.path == "":
        raise ValueError("El enlace debe apuntar a una pista de Spotify o YouTube.")
    return value


def cover_data(path):
    from PIL import Image, ImageOps

    try:
        with Image.open(path) as source:
            if source.format not in {"PNG", "JPEG", "WEBP"} or source.size != (1500, 1500):
                raise ValueError("La portada debe ser PNG, JPG o WebP de 1500 × 1500 píxeles.")
            cover = ImageOps.exif_transpose(source).convert("RGBA")
    except (OSError, Image.DecompressionBombError) as error:
        raise ValueError("No se pudo leer la imagen de portada.") from error
    original, thumbnail = BytesIO(), BytesIO()
    cover.save(original, "PNG")
    cover.resize((384, 384), Image.Resampling.LANCZOS).save(thumbnail, "WEBP", quality=88, method=5)
    return original.getvalue(), thumbnail.getvalue()


def write_artwork(path, data):
    staged = NamedTemporaryFile(dir=path.parent, prefix=".radio-cover-", suffix=".tmp", delete=False)
    temporary = Path(staged.name)
    try:
        with staged:
            staged.write(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class ManagedStations:
    def __init__(self, project):
        self.root = Path(project).resolve()
        self.database = self.root / MEDIA_DIRECTORY / "managed-stations.sqlite3"

    @contextmanager
    def _read(self):
        if not self.database.is_file() or self.database.resolve() != self.database:
            yield None
            return
        with closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            yield db

    @contextmanager
    def _write(self):
        self.database.parent.mkdir(parents=True, exist_ok=True)
        if self.database.resolve() != self.database:
            raise ValueError("La ruta del catálogo de emisoras no es válida.")
        with closing(sqlite3.connect(self.database, timeout=10)) as db, db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                CREATE TABLE IF NOT EXISTS stations (
                    id TEXT PRIMARY KEY,
                    number INTEGER UNIQUE NOT NULL,
                    created_at INTEGER NOT NULL,
                    data TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS media_paths (
                    path TEXT PRIMARY KEY,
                    station TEXT NOT NULL REFERENCES stations(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL
                )
            """)
            yield db

    def list_stations(self):
        with self._read() as db:
            if db is None:
                return []
            return [json.loads(data) for data, in db.execute("SELECT data FROM stations ORDER BY number")]

    def built_in_shelves(self):
        # The same data module defines the built-in station order in the web interface.
        try:
            source = (self.root / "js/station-shelves.js").read_text(encoding="utf-8-sig").strip()
            return json.loads(source.removeprefix("export default ").removesuffix(";"))
        except FileNotFoundError:
            return []

    def list_published_stations(self):
        shelves = self.built_in_shelves()
        try:
            manifest = json.loads((self.root / MEDIA_DIRECTORY / "manifest.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            manifest = {}
        if not isinstance(manifest, dict):
            manifest = {}
        builtins = [{"id": row["id"], "title": row["name"], "section": row["section"],
                     "cover": Path(row["cover"]).name, "tracks": manifest.get(row["id"], [])}
                    for row in shelves]
        return [*builtins, *self.list_stations()]

    def allows_path(self, relative):
        if not (relative.startswith(COVER_DIRECTORY + "/") or relative.startswith(MEDIA_DIRECTORY + "/managed-tracks/")):
            return False
        with self._read() as db:
            if db is not None and db.execute("SELECT 1 FROM media_paths WHERE path = ?", (relative,)).fetchone():
                return True
        return bool(re.fullmatch(r"assets/covers/\d+-[a-z0-9-]+\.webp", relative)) and any(
            row["cover"] == relative for row in self.built_in_shelves()
        )

    def audio_paths(self):
        with self._read() as db:
            if db is None:
                return ()
            return tuple(self.root / path for path, in db.execute("SELECT path FROM media_paths WHERE kind = 'audio'"))

    def _clean_tracks(self, tracks):
        if not isinstance(tracks, (list, tuple)) or not 1 <= len(tracks) <= MAX_TRACKS:
            raise ValueError(f"Añade entre 1 y {MAX_TRACKS} pistas para publicar.")
        result = []
        for track in tracks:
            if not isinstance(track, dict):
                raise ValueError("Hay una pista que no se pudo leer.")
            clean = {
                "title": station_text(track.get("title"), "Título de pista", 300),
                "artist": station_text(track.get("artist") or "", "Intérprete", 300, empty=True),
            }
            duration = track.get("durationMs")
            if duration is None and type(track.get("duration")) in (int, float):
                duration = track["duration"] * 1000
            if duration is not None:
                if type(duration) not in (int, float) or not 0 <= duration <= 86_400_000 or not math.isfinite(duration):
                    raise ValueError("La duración de una pista no es válida.")
                clean["durationMs"] = round(duration)

            source = track.get("src")
            if source:
                if not isinstance(source, str) or not TRACK_PATH.fullmatch(source):
                    raise ValueError("La pista debe estar en la carpeta de audio de emisoras gestionadas.")
                path = self.root / MEDIA_DIRECTORY / source
                if path.resolve() != path or not path.is_file() or not path.stat().st_size:
                    raise ValueError("Falta un archivo de audio de la lista.")
                clean["src"] = source
            if track.get("externalUrl"):
                clean["externalUrl"] = provider_url(track["externalUrl"])
            if "src" not in clean and "externalUrl" not in clean:
                raise ValueError("Cada pista debe tener audio local o un enlace de origen.")
            result.append(clean)
        return result

    def _next_number(self, db, artwork):
        current, = db.execute("SELECT max(number) FROM stations").fetchone()
        last = max(LAST_BUILTIN_COVER, current or 0)
        for folder in artwork:
            for path in folder.iterdir():
                if path.suffix.casefold() in {".png", ".webp"} and (prefix := re.match(r"^([0-9]{1,9})-", path.name)):
                    last = max(last, int(prefix[1]))
        return last + 1

    def publish(self, name, section, cover_path, tracks):
        title = station_text(name, "Nombre de emisora", 100)
        if not isinstance(section, str) or section not in SECTIONS:
            raise ValueError("Selecciona una sección de la radio.")
        tracks = self._clean_tracks(tracks)
        original, thumbnail = cover_data(cover_path)
        ascii_title = normalize("NFKD", title.casefold()).encode("ascii", "ignore").decode("ascii")
        slug = "-".join(re.findall(r"[a-z0-9]+", ascii_title))[:65].strip("-") or "emisora"
        artwork = (self.root / ORIGINAL_DIRECTORY, self.root / COVER_DIRECTORY)
        for folder in artwork:
            folder.mkdir(parents=True, exist_ok=True)
            if folder.resolve() != folder:
                raise ValueError("La ruta de portadas no es válida.")

        written = []
        try:
            with self._write() as db:
                number = self._next_number(db, artwork)
                prefix = f"{number}-{slug}"
                station_id = f"managed-{prefix}"[:48].rstrip("-")
                previous, = db.execute("SELECT max(created_at) FROM stations").fetchone()
                station = {
                    "id": station_id, "title": title, "section": section, "scene": "city",
                    "cover": f"{prefix}.webp", "createdAt": max(time_ns() // 1_000_000, (previous or 0) + 1),
                    "tracks": tracks,
                }
                paths = (artwork[0] / f"{prefix}.png", artwork[1] / station["cover"])
                for path, data in zip(paths, (original, thumbnail)):
                    if path.exists() or path.is_symlink():
                        raise ValueError("Ya existe una portada con ese número.")
                    write_artwork(path, data)
                    written.append(path)
                db.execute("INSERT INTO stations VALUES (?, ?, ?, ?)",
                           (station_id, number, station["createdAt"], json.dumps(station, ensure_ascii=False)))
                audio = {f"{MEDIA_DIRECTORY}/{track['src']}" for track in tracks if "src" in track}
                db.executemany("INSERT INTO media_paths VALUES (?, ?, 'audio') ON CONFLICT(path) DO NOTHING",
                               ((path, station_id) for path in audio))
                db.execute("INSERT INTO media_paths VALUES (?, ?, 'cover')", (f"{COVER_DIRECTORY}/{station['cover']}", station_id))
        except Exception:
            for path in written:
                path.unlink(missing_ok=True)
            raise
        return station
