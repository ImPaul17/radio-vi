"""Read ordered Spotify track metadata without acquiring Spotify audio."""

import base64
import csv
import json
import math
import os
from pathlib import Path
import re
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


KINDS = {"playlist", "album", "track"}
IDENTIFIER = re.compile(r"[a-zA-Z0-9]{22}")
SHORT_HOSTS = {"spotify.link", "spotify.app.link", "spoti.fi"}
PUBLIC_HOSTS = SHORT_HOSTS | {"open.spotify.com", "play.spotify.com"}
PUBLIC_ORIGIN = "https://open.spotify.com"
API_ORIGIN = "https://api.spotify.com"
LIMIT = 8 * 1024 * 1024
VIEWPORT = {"width": 1250, "height": 850}
WIDGET_DATA = re.compile(r'<script\b[^>]*\bid="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
PUBLIC_DATA = re.compile(r'<script\b[^>]*\bid="initialState"[^>]*>(.*?)</script>', re.S)
SHORT_DESTINATION = re.compile(r'''\bhref\s*=\s*["'](https://open\.spotify\.com/(?:intl-[a-zA-Z-]+/)?(?:playlist|album|track)/[A-Za-z0-9]{22})(?=[?/#"'])''')


def _host(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.username or parts.password or parts.port is not None:
        return None
    return parts.hostname


def is_spotify_source(source):
    source = str(source).strip()
    if source.startswith("spotify:"):
        return True
    try:
        return _host(source) in PUBLIC_HOSTS
    except ValueError:
        return False


class _ProviderRedirect(HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _host(newurl) not in self.hosts:
            raise ValueError("El enlace redirige fuera de Spotify.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read(url, *, token=None):
    if token:
        hosts = set()  # Spotify API pagination never needs to redirect authenticated requests.
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    else:
        hosts = PUBLIC_HOSTS
        headers = {"User-Agent": "Mozilla/5.0"}
    with build_opener(_ProviderRedirect(hosts)).open(Request(url, headers=headers), timeout=15) as response:
        data = response.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError("Spotify devolvió una respuesta demasiado grande.")
        return data, response.geturl()


def _source_parts(source):
    source = str(source).strip()
    if source.startswith("spotify:"):
        parts = source.split(":")[1:]
        if len(parts) == 4 and parts[0] == "user" and parts[2] == "playlist":
            parts = parts[2:]
    else:
        host = _host(source)
        if host in SHORT_HOSTS or host == "play.spotify.com":
            try:
                document, source = _read(source)
                if _host(source) in SHORT_HOSTS:
                    link = SHORT_DESTINATION.search(document.decode("utf-8"))
                    if link:
                        source = link[1]
            except (OSError, ValueError) as error:
                raise ValueError("No se pudo abrir el enlace corto de Spotify. Prueba con el enlace completo.") from error
            host = _host(source)
        if host != "open.spotify.com":
            raise ValueError("Usa un enlace HTTPS o una URI de Spotify.")
        parts = urlsplit(source).path.strip("/").split("/")
        if parts[0].startswith("intl-"):
            parts = parts[1:]
        if parts and parts[0] == "embed":
            parts = parts[1:]
        if len(parts) == 4 and parts[0] == "user" and parts[2] == "playlist":
            parts = parts[2:]
    if len(parts) != 2 or parts[0] not in KINDS or not IDENTIFIER.fullmatch(parts[1]):
        raise ValueError("Usa un enlace de una canción, álbum o playlist de Spotify.")
    return parts[0], parts[1]


def _duration(value):
    try:
        duration = float(value)
    except (ValueError, TypeError):
        return 0
    return round(duration) if math.isfinite(duration) and duration > 0 else 0


def _track(identifier, title, artist, duration, explicit=None):
    if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier) or not isinstance(title, str) or not title.strip():
        return None
    track = {"title": title.strip(), "artist": artist.strip() if isinstance(artist, str) else "",
             "durationMs": _duration(duration), "externalUrl": f"{PUBLIC_ORIGIN}/track/{identifier}"}
    if isinstance(explicit, bool):
        track["explicit"] = explicit
    return track


def _artists(row):
    artists = row.get("artists") or []
    if not isinstance(artists, list):
        return ""
    return ", ".join(artist["name"] for artist in artists
                     if isinstance(artist, dict) and isinstance(artist.get("name"), str) and artist["name"])


def _widget(kind, identifier):
    try:
        document, _ = _read(f"{PUBLIC_ORIGIN}/embed/{kind}/{identifier}")
        data = WIDGET_DATA.search(document.decode("utf-8"))
        if not data:
            return []
        entity = json.loads(data[1])["props"]["pageProps"]["state"]["data"]["entity"]
        rows = [entity] if kind == "track" else entity.get("trackList", [])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    if not isinstance(rows, list):
        return []
    tracks = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("uri"), str) or not row["uri"].startswith("spotify:track:"):
            continue
        track = _track(row["uri"].removeprefix("spotify:track:"), row.get("title") or row.get("name"),
                       row.get("subtitle") or _artists(row), row.get("duration"), row.get("isExplicit"))
        if track:
            tracks.append(track)
    return tracks


def _public_count(kind, identifier):
    try:
        document, _ = _read(f"{PUBLIC_ORIGIN}/{kind}/{identifier}")
        script = PUBLIC_DATA.search(document.decode("utf-8"))
        if not script:
            return None
        entity = json.loads(base64.b64decode(script[1]))["entities"]["items"][f"spotify:{kind}:{identifier}"]
        for key in ("content", "tracks"):
            section = entity.get(key)
            if isinstance(section, dict):
                count = section.get("totalCount", section.get("total"))
                if type(count) is int and count >= 0:
                    return count
        for key in ("totalTracks", "totalCount"):
            if type(entity.get(key)) is int and entity[key] >= 0:
                return entity[key]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def _api_catalog(kind, identifier, token):
    route = f"/v1/{kind}s/{identifier}"
    if kind != "track":
        route += "/items" if kind == "playlist" else "/tracks"
    url = f"{API_ORIGIN}{route}"
    seen = set()
    tracks = []
    received = 0
    expected = None
    while url:
        if url in seen or _host(url) != "api.spotify.com" or urlsplit(url).path != route:
            raise ValueError("Spotify devolvió una página de catálogo incorrecta.")
        seen.add(url)
        raw, _ = _read(url, token=token)
        page = json.loads(raw)
        if not isinstance(page, dict):
            raise ValueError("No se pudo leer el catálogo de Spotify.")
        rows = [page] if kind == "track" else page["items"]
        if not isinstance(rows, list):
            raise ValueError("No se pudo leer el catálogo de Spotify.")
        received += len(rows)
        if expected is None and type(page.get("total")) is int:
            expected = page["total"]
        for row in rows:
            if kind == "playlist" and isinstance(row, dict):
                row = row.get("item") or row.get("track")
            if not isinstance(row, dict) or row.get("type", "track") != "track" or row.get("is_local"):
                continue
            track = _track(row.get("id"), row.get("name"), _artists(row), row.get("duration_ms"), row.get("explicit"))
            if track:
                tracks.append(track)
        url = None if kind == "track" else page.get("next")
    if expected is not None and received != expected:
        raise ValueError(f"Spotify solo devolvió {received} de {expected} entradas en la API.")
    if len(tracks) != received:
        raise ValueError(f"La lista contiene {received - len(tracks)} entradas que Spotify no ofrece como pistas.")
    return tracks


_READ_VISIBLE = r"""
() => Array.from(document.querySelectorAll('[data-testid="tracklist-row"]'), row => {
  const cells = Array.from(row.querySelectorAll('[role="gridcell"]'));
  const link = row.querySelector('a[data-testid="internal-track-link"], a[href*="/track/"]');
  const index = Number(cells[0]?.innerText.trim());
  const position = Number(row.closest('[aria-rowindex]')?.getAttribute('aria-rowindex')) - 1;
  const clock = cells.at(-1)?.innerText.trim() || '';
  const seconds = /^\d+(?::[0-5]\d)+$/.test(clock)
    ? clock.split(':').reduce((value, part) => value * 60 + Number(part), 0) : 0;
  const explicit = row.querySelector('[data-testid="explicit-label"], [aria-label="Explicit" i], [title="Explicit" i], [aria-label="Explícito" i]');
  return {index: index === position ? index : 0, url: link?.getAttribute('href'), title: link?.innerText,
          artist: Array.from(row.querySelectorAll('a[href*="/artist/"]'), link => link.innerText.trim()).join(', '),
          duration: seconds * 1000, explicit: Boolean(explicit)};
})
"""

_SCROLL = """
() => {
  const row = document.querySelector('[data-testid="tracklist-row"]');
  let scroller = row?.parentElement;
  while (scroller && !(scroller.scrollHeight - scroller.clientHeight > 30 && /auto|scroll/.test(getComputedStyle(scroller).overflowY))) {
    scroller = scroller.parentElement;
  }
  scroller ??= document.scrollingElement;
  const foundEnd = scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 2;
  scroller.scrollBy(0, Math.max(150, Math.min(600, scroller.clientHeight - 90)));
  return foundEnd;
}
"""


def _public_browser(kind, identifier, expected, widget):
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        return []

    tracks_by_position = {}
    try:
        with sync_playwright() as runtime:
            browser = None
            for channel in ("msedge", "chrome", None):
                try:
                    browser = runtime.chromium.launch(channel=channel, timeout=8000)
                    break
                except Error:
                    continue
            if browser is None:
                return []
            with browser:
                page = browser.new_page(viewport=VIEWPORT)
                page.goto(f"{PUBLIC_ORIGIN}/{kind}/{identifier}", wait_until="domcontentloaded", timeout=18000)
                page.locator('[data-testid="tracklist-row"]').first.wait_for(timeout=10000)
                at_end = 0
                for _ in range(max(expected or len(widget), 100) // 3 + 30):
                    for row in page.evaluate(_READ_VISIBLE):
                        position, href = row.get("index"), row.get("url")
                        if type(position) is not int or position < 1 or (expected is not None and position > expected) or not href:
                            continue
                        uri = re.fullmatch(r"(?:https://open\.spotify\.com)?/(?:intl-[a-zA-Z-]+/)?track/([A-Za-z0-9]{22})", href)
                        if not uri:
                            continue
                        track = _track(uri[1], row.get("title"), row.get("artist"),
                                       row.get("duration"), row.get("explicit"))
                        if not track:
                            continue
                        if position <= len(widget) and widget[position - 1]["externalUrl"] == track["externalUrl"]:
                            initial = widget[position - 1]
                            track["artist"] = track["artist"] or initial["artist"]
                            track["durationMs"] = initial["durationMs"] or track["durationMs"]
                            if "explicit" in initial:
                                track["explicit"] = initial["explicit"]
                        tracks_by_position[position] = track
                    if len(tracks_by_position) == expected:
                        break
                    reached_end = page.evaluate(_SCROLL)
                    at_end = at_end + 1 if reached_end else 0
                    if at_end >= 5:
                        break
                    page.wait_for_timeout(350)
    except (OSError, Error):
        return []
    size = expected if expected is not None else max(tracks_by_position, default=0)
    if size < len(widget) or set(tracks_by_position) != set(range(1, size + 1)):
        return []
    return [tracks_by_position[position] for position in range(1, size + 1)]


def spotify_tracks(source):
    """Return every readable Spotify track in playlist order, including duplicates."""
    kind, identifier = _source_parts(source)
    token = os.environ.get("RADIO_VI_SPOTIFY_ACCESS_TOKEN", "").strip()
    if token and re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
        try:
            complete = _api_catalog(kind, identifier, token)
            if complete:
                return complete
        except (URLError, OSError, ValueError, KeyError, TypeError):
            pass
    tracks = _widget(kind, identifier)
    if kind == "track" and tracks:
        return tracks
    expected = _public_count(kind, identifier) if kind != "track" else None
    if tracks and (expected == len(tracks) or (expected is None and len(tracks) < 100)):
        return tracks
    if kind != "track" and (complete := _public_browser(kind, identifier, expected, tracks)):
        return complete
    if expected is not None and expected > len(tracks):
        raise ValueError(f"Se han leído {len(tracks)} de {expected} pistas de Spotify. Importa una exportación CSV completa "
                         "o abre Radio VI con acceso a la API de Spotify.")
    if tracks:
        raise ValueError(f"Spotify muestra {len(tracks)} pistas en la vista previa y no se pudo comprobar la lista completa. "
                         "Importa una exportación CSV de la lista.")
    raise ValueError("No se pudo leer este enlace de Spotify. Comprueba que la lista es pública o importa su archivo CSV.")


def spotify_csv_tracks(path):
    """Read a local Spotify playlist export populated with track identifiers."""
    try:
        with Path(path).open(encoding="utf-8-sig", newline="") as handle:
            preview = handle.read(4096)
            handle.seek(0)
            dialect = csv.Sniffer().sniff(preview, delimiters=",;\t")
            reader = csv.DictReader(handle, dialect=dialect)
            columns = {key.strip().lstrip("\ufeff").casefold(): key for key in (reader.fieldnames or []) if key}

            def value(row, *choices):
                return next((row.get(columns[key]) for key in choices if key in columns), None)

            if not {"track uri", "spotify uri", "uri"} & columns.keys():
                raise ValueError("El CSV debe contener la columna Track URI de Spotify.")
            tracks = []
            for number, row in enumerate(reader, 2):
                if not any(row.values()):
                    continue
                uri = str(value(row, "track uri", "spotify uri", "uri") or "").strip()
                identifier = uri.removeprefix("spotify:track:") if uri.startswith("spotify:track:") else ""
                flag = str(value(row, "explicit") or "").strip().casefold()
                explicit = True if flag in {"true", "1"} else False if flag in {"false", "0"} else None
                track = _track(identifier, value(row, "track name", "name", "title"),
                               value(row, "artist name(s)", "artist name", "artist", "artists"),
                               value(row, "duration (ms)", "duration_ms", "durationms"), explicit)
                if track is None:
                    raise ValueError(f"La fila {number} del CSV no contiene una pista válida de Spotify.")
                tracks.append(track)
    except (OSError, csv.Error, UnicodeError) as error:
        raise ValueError("No se pudo leer el CSV de Spotify.") from error
    if not tracks:
        raise ValueError("El CSV de Spotify no contiene pistas.")
    return tracks
