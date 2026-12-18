"""Serve Radio VI and its private, seekable audio."""

import argparse
from collections import defaultdict, deque
from functools import lru_cache, partial
from hashlib import sha256
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
from threading import Lock
from time import monotonic
from urllib.parse import parse_qs, unquote

from controller_relay import ACCOUNT_RELAY_ROUTES, ControllerRelay, RELAY_ROUTES, RelayError
from fu_releases import start_fu_release_importer
from managed_stations import ManagedStations
from radio_accounts import (
    AccountStore,
    CurrentPinMismatch,
    PIN_MIGRATION_REQUIRED,
    SESSION_AGE,
    token_digest,
    username_key,
    valid_legacy_pin,
    valid_pin,
)


AUDIO_TYPES = {".opus": "audio/ogg", ".m4a": "audio/mp4"}
MEDIA_DIRECTORY = "media/radio-local"
MANIFEST_PATH = f"{MEDIA_DIRECTORY}/manifest.json"
MAX_CONTROLLER_BODY = 2048
MAX_ACCOUNT_BODY = 8192
SESSION_COOKIE = "radio_vi_session"
HEALTH_ROUTE = "/api/health"
CATALOG_ROUTE = "/api/catalog"
PLAYBACK_ORIGIN = "https://impaul17.github.io"
ACCOUNT_ROUTES = frozenset((
    "/api/login", "/api/logout", "/api/pin", "/api/pin/format", "/api/pin/migrate", "/api/pin/recover",
    "/api/pin/verify", "/api/stations", "/api/promotions",
))
AUTHENTICATED_RELAY_ROUTES = ACCOUNT_RELAY_ROUTES | frozenset(("/controller/session", "/controller/poll", "/controller/close"))
CORS_HEADERS = ("Authorization", "Content-Type", "Range", "If-Range")


def public_files(root, *, media_only=False):
    paths = {
        "index.html", "style.css", "auth.css", "my-stations.css", "account.css", "controller.html", "controller.css",
        "notas-de-parche.html", "release-notes.css", "release-notes.json",
        "assets/favicon.ico", "assets/radio-vi-icon.ico",
        "media/fonts/GTAArtDeco-Condensed-Bold.ttf",
        f"{MEDIA_DIRECTORY}/power.wav",
        f"{MEDIA_DIRECTORY}/tune.wav",
        MANIFEST_PATH,
    }
    for directory, suffixes in (
        ("assets", {".png", ".webp"}), ("assets/covers", {".webp"}),
        ("assets/fonts", {".css", ".woff2"}), ("js", {".js"}),
    ):
        folder = root / directory
        if not folder.is_dir():
            continue
        paths.update(
            path.relative_to(root).as_posix()
            for path in folder.iterdir()
            if path.suffix.lower() in suffixes
        )
    return paths | manifest_audio_paths(root)


def file_version(path):
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size, stat.st_ino


def manifest_audio_paths(root):
    path = root / MANIFEST_PATH
    try:
        return read_manifest_audio_paths(path, file_version(path))
    except (OSError, ValueError):
        return frozenset()


@lru_cache(maxsize=8)
def read_manifest_audio_paths(path, _version):
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(manifest, dict):
        return frozenset()
    paths = set()
    for tracks in manifest.values():
        if not isinstance(tracks, list):
            continue
        for track in tracks:
            if not isinstance(track, dict) or not isinstance(track.get("src"), str):
                continue
            source = unquote(track["src"])
            relative = PurePosixPath(source)
            if not relative.is_absolute() and ".." not in relative.parts and not any(char in source for char in "\\:\x00"):
                if relative.suffix.lower() in AUDIO_TYPES:
                    paths.add(f"{MEDIA_DIRECTORY}/{relative.as_posix()}")
    return frozenset(paths)


def private_file(path):
    return path == MANIFEST_PATH or path.startswith(f"{MEDIA_DIRECTORY}/") and PurePosixPath(path).suffix.lower() in AUDIO_TYPES


@lru_cache(maxsize=4)
def read_promotions(path, version):
    """Keep the promo codes, extra tracks and artwork out of the public catalogue."""
    if not version:
        return {}, {}
    offers = json.loads(path.read_text(encoding="utf-8-sig"))
    protected = {}
    for offer in offers.values():
        station = offer["station"]
        station_id = station["id"]
        folder = f"{MEDIA_DIRECTORY}/extra-radio/{station_id}/"
        files = [station["cover"], *(f"{MEDIA_DIRECTORY}/{track['src']}" for track in offer["bonus"])]
        for name in files:
            if not name.startswith(folder) or not re.fullmatch(r"[a-z0-9-]+\.(?:webp|m4a|opus)", name[len(folder):]):
                raise ValueError("Archivo de promoción no válido.")
            protected[name] = station_id
    return offers, protected


class LoginAttempts:
    def __init__(self):
        self.lock = Lock()
        self.timeline = deque()
        self.counts = defaultdict(int)

    def allow(self, source, account):
        now = monotonic()
        keys = ("source", source), ("account", account)
        with self.lock:
            while self.timeline and now - self.timeline[0][0] >= 600:
                _, expired = self.timeline.popleft()
                for key in expired:
                    self.counts[key] -= 1
                    if not self.counts[key]:
                        del self.counts[key]
            if len(self.timeline) >= 180 or any(self.counts.get(key, 0) >= limit for key, limit in zip(keys, (30, 6))):
                return False
            for key in keys:
                self.counts[key] += 1
            self.timeline.append((now, keys))
            return True


class RadioHandler(SimpleHTTPRequestHandler):
    pin_recovery_attempts = LoginAttempts()

    def __init__(self, *args, relay, accounts, attempts, pin_attempts, allowed_files, media_paths, **kwargs):
        self.relay = relay
        self.accounts = accounts
        self.attempts = attempts
        self.pin_attempts = pin_attempts
        self.allowed_files = allowed_files
        self.media_paths = media_paths
        self.managed_stations = ManagedStations(kwargs.get("directory") or os.getcwd())
        config = Path(kwargs.get("directory") or os.getcwd()) / "private/promotions.json"
        self.promotions, self.reward_files = read_promotions(config, file_version(config))
        super().__init__(*args, **kwargs)

    def unlocked_offers(self, profile):
        return [offer for offer in self.promotions.values()
                if offer["station"]["id"] in profile["unlockedStations"]]

    def public_path_allowed(self, path):
        root = Path(self.directory)
        if path == root:
            path /= "index.html"
        try:
            relative = path.relative_to(root).as_posix()
            return (
                (relative in self.allowed_files or relative in self.reward_files or self.managed_stations.allows_path(relative)
                 or (private_file(relative) and relative in manifest_audio_paths(root)))
                and path.resolve() == path
                and path.is_file()
            )
        except (OSError, ValueError, sqlite3.Error):
            return False

    def end_headers(self):
        if getattr(self, "private_response", False):
            self.send_header("Cache-Control", "private, no-store")
        elif getattr(self, "revalidate_ui", False):
            self.send_header("Cache-Control", "no-cache")
        if getattr(self, "public_health_response", False):
            self.send_header("Access-Control-Allow-Origin", "*")
        else:
            vary = "Origin, Access-Control-Request-Method, Access-Control-Request-Headers" if self.command == "OPTIONS" else "Origin"
            self.send_header("Vary", vary)
            if self.pages_request():
                self.send_header("Access-Control-Allow-Origin", PLAYBACK_ORIGIN)
                self.send_header("Access-Control-Expose-Headers", "Accept-Ranges, Content-Range")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def read_json(self, limit):
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,4}", lengths[0]):
            raise RelayError(HTTPStatus.BAD_REQUEST, "Longitud de solicitud no válida.")
        length = int(lengths[0])
        if length > limit:
            raise RelayError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Solicitud demasiado grande.")
        if self.headers.get_content_type() != "application/json":
            raise RelayError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Envía la solicitud como JSON.")

        previous_timeout = self.connection.gettimeout()
        try:
            self.connection.settimeout(3)
            body = self.rfile.read(length)
            payload = json.loads(body) if len(body) == length else None
        except (OSError, ValueError, RecursionError):
            raise RelayError(HTTPStatus.BAD_REQUEST, "Solicitud JSON no válida.") from None
        finally:
            self.connection.settimeout(previous_timeout)
        if not isinstance(payload, dict):
            raise RelayError(HTTPStatus.BAD_REQUEST, "Solicitud JSON no válida.")
        return payload

    def send_json(self, status, result, *, cookie=None, health=False):
        self.public_health_response = health
        encoded = json.dumps(result, separators=(",", ":")).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(encoded)))
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(encoded)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def pages_request(self):
        return getattr(self, "headers", {}).get("Origin") == PLAYBACK_ORIGIN

    def same_origin_request(self):
        origin = self.headers.get("Origin")
        return origin is None or origin == f"{self.request_scheme()}://{self.headers.get('Host')}"

    def session_token(self):
        if self.pages_request():
            scheme, _, token = self.headers.get("Authorization", "").partition(" ")
            return token if scheme.casefold() == "bearer" else None
        if not self.same_origin_request():
            return None
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get(SESSION_COOKIE)
        except CookieError:
            return None
        return cookie.value if cookie is not None else None

    def request_scheme(self):
        return "https" if self.headers.get("X-Forwarded-Proto") == "https" else "http"

    def session_cookie(self, token="", *, age=SESSION_AGE):
        cookie = SimpleCookie()
        cookie[SESSION_COOKIE] = token
        session = cookie[SESSION_COOKIE]
        session["path"] = "/"
        session["max-age"] = age
        session["httponly"] = True
        session["samesite"] = "Lax"
        if self.request_scheme() == "https":
            session["secure"] = True
        return session.OutputString()

    def require_profile(self):
        profile = self.accounts.profile(self.session_token())
        if profile is None:
            raise RelayError(HTTPStatus.UNAUTHORIZED, "Inicia sesión para entrar en Radio VI.")
        return profile

    def media_authorized(self, required_station=None):
        profile = self.accounts.profile(self.session_token())
        if profile is not None:
            return not required_station or required_station in profile["unlockedStations"]
        if not (self.pages_request() or self.same_origin_request()):
            return False
        try:
            tokens = parse_qs(self.path.partition("?")[2], max_num_fields=16).get("mediaToken", [])
        except ValueError:
            return False
        return len(tokens) == 1 and self.accounts.allows_media(tokens[0], required_station)

    def send_profile(self, token, profile, *, issue_session=False):
        if self.pages_request():
            result = {**profile, "mediaToken": self.accounts.media_token(token)}
            if issue_session:
                result["sessionToken"] = token
            self.send_json(HTTPStatus.OK, result)
        else:
            cookie = self.session_cookie(token) if issue_session else None
            self.send_json(HTTPStatus.OK, profile, cookie=cookie)

    def login_source(self):
        try:
            return str(ip_address(self.headers.get("CF-Connecting-IP", "")))
        except ValueError:
            return self.client_address[0]

    def account_key(self, payload):
        try:
            _, account = username_key(payload.get("username"))
        except ValueError:
            return ""
        return self.accounts.resolve_key(account)

    def check_attempt(self, attempts, account):
        if not attempts.allow(self.login_source(), account):
            raise RelayError(HTTPStatus.TOO_MANY_REQUESTS, "Demasiados intentos. Prueba de nuevo en unos minutos.")

    def finish_login(self, result):
        if result is None:
            raise RelayError(HTTPStatus.UNAUTHORIZED, "Usuario o PIN incorrectos.")
        if result is PIN_MIGRATION_REQUIRED:
            self.send_json(HTTPStatus.OK, {"migrationRequired": True})
            return
        self.accounts.logout(self.session_token())
        token, profile = result
        self.send_profile(token, profile, issue_session=True)

    def login(self, payload):
        account = self.account_key(payload)
        self.check_attempt(self.attempts, account)
        self.finish_login(self.accounts.login(account, payload.get("pin")))

    def migrate_pin(self, payload):
        account = self.account_key(payload)
        current_pin, new_pin = payload.get("currentPin"), payload.get("newPin")
        if not valid_pin(new_pin):
            raise RelayError(HTTPStatus.BAD_REQUEST, "El nuevo PIN debe tener 4 cifras.")
        self.check_attempt(self.pin_attempts, account)
        self.finish_login(self.accounts.migrate_pin(account, current_pin, new_pin))

    def recover_pin(self, payload):
        token, new_pin = payload.get("token"), payload.get("newPin")
        if not valid_pin(new_pin):
            raise RelayError(HTTPStatus.BAD_REQUEST, "El nuevo PIN debe tener 4 cifras.")
        digest = token_digest(token)
        self.check_attempt(self.pin_recovery_attempts, digest)
        result = self.accounts.recover_pin(token, new_pin)
        if result is None:
            raise RelayError(HTTPStatus.GONE, "El enlace de recuperación no es válido o ha caducado.")
        self.finish_login(result)

    def current_pin_request(self, payload):
        profile = self.require_profile()
        current_pin = payload.get("currentPin")
        if not (valid_pin(current_pin) or valid_legacy_pin(current_pin)):
            raise RelayError(HTTPStatus.BAD_REQUEST, "Introduce el PIN actual.")
        _, account = username_key(profile["username"])
        return current_pin, account

    def verify_pin(self, payload):
        current_pin, account = self.current_pin_request(payload)
        self.check_attempt(self.pin_attempts, account)
        try:
            verified = self.accounts.verify_pin(self.session_token(), current_pin)
        except CurrentPinMismatch as error:
            raise RelayError(HTTPStatus.FORBIDDEN, str(error)) from error
        if not verified:
            raise RelayError(HTTPStatus.UNAUTHORIZED, "Inicia sesión para entrar en Radio VI.")
        self.send_json(HTTPStatus.OK, {"verified": True})

    def change_pin(self, payload):
        current_pin, account = self.current_pin_request(payload)
        new_pin = payload.get("newPin")
        if not valid_pin(new_pin):
            raise RelayError(HTTPStatus.BAD_REQUEST, "El nuevo PIN debe tener 4 cifras.")
        self.check_attempt(self.pin_attempts, account)
        try:
            result = self.accounts.change_pin(self.session_token(), current_pin, new_pin)
        except CurrentPinMismatch as error:
            raise RelayError(HTTPStatus.FORBIDDEN, str(error)) from error
        if result is None:
            raise RelayError(HTTPStatus.UNAUTHORIZED, "Inicia sesión para entrar en Radio VI.")
        token, profile = result
        self.send_profile(token, profile, issue_session=True)

    def redeem_promotion(self, payload):
        self.require_profile()
        code = payload.get("code")
        if not isinstance(code, str) or not 3 <= len(code.strip()) <= 18:
            raise RelayError(HTTPStatus.BAD_REQUEST, "El código debe tener entre 3 y 18 caracteres.")
        offer = self.promotions.get(sha256(code.strip().upper().encode()).hexdigest())
        if not offer:
            raise RelayError(HTTPStatus.NOT_FOUND, "Código no válido.")
        station = offer["station"]["id"]
        unlocked = self.accounts.unlock_station(self.session_token(), station)
        if unlocked is None:
            raise RelayError(HTTPStatus.UNAUTHORIZED, "Inicia sesión para entrar en Radio VI.")
        self.send_json(HTTPStatus.OK, {"station": station, "alreadyUnlocked": not unlocked})

    def handle_account(self, payload):
        if self.path == "/api/login":
            self.login(payload)
        elif self.path == "/api/logout":
            self.accounts.logout(self.session_token())
            cookie = None if self.pages_request() else self.session_cookie(age=0)
            self.send_json(HTTPStatus.OK, {}, cookie=cookie)
        elif self.path == "/api/pin":
            self.change_pin(payload)
        elif self.path == "/api/pin/verify":
            self.verify_pin(payload)
        elif self.path == "/api/pin/format":
            account = self.account_key(payload)
            self.send_json(HTTPStatus.OK, {"length": self.accounts.pin_length(account)})
        elif self.path == "/api/pin/migrate":
            self.migrate_pin(payload)
        elif self.path == "/api/pin/recover":
            self.recover_pin(payload)
        elif self.path == "/api/promotions":
            self.redeem_promotion(payload)
        else:
            profile = self.require_profile()
            selected = payload.get("stations")
            for offer in self.promotions.values():
                station = offer["station"]["id"]
                if isinstance(selected, list) and station in selected and station not in profile["unlockedStations"]:
                    raise RelayError(HTTPStatus.BAD_REQUEST, "Emisora no disponible.")
            try:
                profile = self.accounts.save_stations(self.session_token(), selected)
            except ValueError as error:
                raise RelayError(HTTPStatus.BAD_REQUEST, str(error)) from error
            if profile is None:
                raise RelayError(HTTPStatus.UNAUTHORIZED, "Inicia sesión para entrar en Radio VI.")
            self.send_json(HTTPStatus.OK, profile)

    def do_POST(self):
        if self.path not in RELAY_ROUTES and self.path not in ACCOUNT_ROUTES:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            if not (self.pages_request() or self.same_origin_request()):
                raise RelayError(HTTPStatus.FORBIDDEN, "La solicitud debe venir de Radio VI.")
            if self.path in ACCOUNT_ROUTES:
                self.handle_account(self.read_json(MAX_ACCOUNT_BODY))
                return
            account = None
            if self.path in AUTHENTICATED_RELAY_ROUTES:
                _, account = username_key(self.require_profile()["username"])
            result = self.relay.handle(self.path, self.read_json(MAX_CONTROLLER_BODY), account=account)
            self.send_json(HTTPStatus.OK, result)
        except RelayError as error:
            self.send_json(error.status, {"error": str(error)})

    def do_OPTIONS(self):
        method = self.headers.get("Access-Control-Request-Method")
        route = self.path.partition("?")[0]
        if method == "POST":
            known_route = route in ACCOUNT_ROUTES or route in RELAY_ROUTES
        elif method in {"GET", "HEAD"}:
            known_route = route in {HEALTH_ROUTE, CATALOG_ROUTE, "/api/session", "/" + MANIFEST_PATH} or self.public_path_allowed(
                Path(self.translate_path(self.path))
            )
        else:
            known_route = False
        requested = {header.strip().casefold() for header in self.headers.get("Access-Control-Request-Headers", "").split(",") if header.strip()}
        if not self.pages_request() or not known_route or not requested.issubset(
            header.casefold() for header in CORS_HEADERS
        ):
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", ", ".join(CORS_HEADERS))
        self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def media_ready(self):
        root = Path(self.directory)
        if self.public_path_allowed(root / MANIFEST_PATH) and any(
            self.public_path_allowed(path) and self.has_audio_sample(path) for path in self.media_paths
        ):
            return True
        try:
            return any(self.public_path_allowed(path) and self.has_audio_sample(path) for path in self.managed_stations.audio_paths())
        except (OSError, sqlite3.Error):
            return False

    @staticmethod
    def has_audio_sample(path):
        try:
            with path.open("rb") as audio:
                return len(audio.read(64)) == 64
        except OSError:
            return False

    def get_api(self):
        route = self.path.partition("?")[0]
        if route == HEALTH_ROUTE:
            ready = self.media_ready()
            status = HTTPStatus.OK if ready else HTTPStatus.SERVICE_UNAVAILABLE
            self.send_json(status, {"service": "radio-vi", "private": True, "ready": ready}, health=True)
            return True
        if route == "/api/session":
            try:
                self.send_profile(self.session_token(), self.require_profile())
            except RelayError as error:
                self.send_json(error.status, {"error": str(error)})
            return True
        if route == CATALOG_ROUTE:
            try:
                profile = self.require_profile()
                rewards = [offer["station"] for offer in self.unlocked_offers(profile)]
                manifest = Path(self.directory) / MANIFEST_PATH
                version = f"{file_version(manifest)}/{file_version(self.managed_stations.database)}"
                self.send_json(HTTPStatus.OK, {
                    "stations": [
                        {key: value for key, value in station.items() if key != "tracks"}
                        for station in self.managed_stations.list_stations()
                    ],
                    "builtIn": self.managed_stations.built_in_shelves() + rewards,
                    "libraryVersion": version + "/" + ",".join(station["id"] for station in rewards),
                })
            except RelayError as error:
                self.send_json(error.status, {"error": str(error)})
            except (OSError, ValueError, sqlite3.Error):
                self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "El catálogo no está disponible."})
            return True
        return False

    def do_GET(self):
        if not self.get_api():
            super().do_GET()

    def do_HEAD(self):
        if not self.get_api():
            super().do_HEAD()

    def log_request(self, code="-", size="-"):
        route = getattr(self, "path", "").partition("?")[0]
        # A connected phone produces many small state requests.
        if (route in RELAY_ROUTES or route == CATALOG_ROUTE) and code in (HTTPStatus.OK, HTTPStatus.NO_CONTENT):
            return
        self.log_message('"%s %s %s" %s %s', self.command or "", route, self.request_version, str(code), str(size))

    def log_error(self, format, *args):
        message, query, _ = (format % args).partition("?")
        self.log_message("%s", message + (" [consulta omitida]" if query else ""))

    def send_head(self):
        self.remaining = None
        self.private_response = False
        self.revalidate_ui = False
        path = Path(self.translate_path(self.path))
        relative = path.relative_to(self.directory).as_posix()
        if relative == MANIFEST_PATH:
            return self.send_manifest(path)
        if not self.public_path_allowed(path):
            self.send_error(HTTPStatus.NOT_FOUND)
            return None
        reward = self.reward_files.get(relative)
        if reward or private_file(relative):
            try:
                if not self.media_authorized(reward):
                    if reward:
                        raise RelayError(HTTPStatus.NOT_FOUND, "Archivo no disponible.")
                    raise RelayError(HTTPStatus.UNAUTHORIZED, "Inicia sesión para entrar en Radio VI.")
            except RelayError as error:
                self.send_json(error.status, {"error": str(error)})
                return None
            self.private_response = True
        else:
            self.revalidate_ui = relative == "." or path.suffix.lower() in {".html", ".js", ".css", ".json"}

        content_type = AUDIO_TYPES.get(path.suffix.lower())
        if not content_type or not path.is_file():
            return super().send_head()

        try:
            audio = path.open("rb")
        except OSError:
            self.send_error(HTTPStatus.NOT_FOUND)
            return None

        stat = os.fstat(audio.fileno())
        modified = self.date_time_string(stat.st_mtime)
        request = self.headers.get("Range", "")
        match = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", request)
        if self.command == "GET" and match and any(match.groups()) and self.headers.get("If-Range", modified) == modified:
            first, last = match.groups()
            start = int(first) if first else max(0, stat.st_size - int(last))
            end = min(int(last), stat.st_size - 1) if first and last else stat.st_size - 1
            if start > end:
                audio.close()
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{stat.st_size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return None

            audio.seek(start)
            self.remaining = end - start + 1
            self.send_response(HTTPStatus.PARTIAL_CONTENT)
            self.send_header("Content-Range", f"bytes {start}-{end}/{stat.st_size}")
        else:
            self.send_response(HTTPStatus.OK)

        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(stat.st_size if self.remaining is None else self.remaining))
        self.send_header("Last-Modified", modified)
        self.end_headers()
        return audio

    def send_manifest(self, path):
        try:
            profile = self.require_profile()
            rewards = self.unlocked_offers(profile)
            stations = self.managed_stations.list_stations()
            has_base = self.public_path_allowed(path)
            if not stations and not rewards:
                if has_base:
                    self.private_response = True
                    return super().send_head()
                self.send_error(HTTPStatus.NOT_FOUND)
                return None
            manifest = json.loads(path.read_text(encoding="utf-8-sig")) if has_base else {}
            if not isinstance(manifest, dict):
                raise ValueError("El catálogo base no es válido.")
            manifest.update({station["id"]: station["tracks"] for station in stations})
            for offer in rewards:
                manifest[offer["station"]["id"]] = manifest[offer["base"]] + offer["bonus"]
            self.send_json(HTTPStatus.OK, manifest)
        except RelayError as error:
            self.send_json(error.status, {"error": str(error)})
        except (OSError, ValueError, sqlite3.Error):
            self.send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "El catálogo no está disponible."})
        return None

    def copyfile(self, source, outputfile):
        try:
            if self.remaining is None:
                super().copyfile(source, outputfile)
                return

            while self.remaining:
                block = source.read(min(self.remaining, 64 * 1024))
                if not block:
                    break
                outputfile.write(block)
                self.remaining -= len(block)
        except (BrokenPipeError, ConnectionResetError):
            # The browser cancels requests when the listener switches stations.
            pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=4174)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--public", action="store_true", help="Compatibility option for the original launcher.")
    mode.add_argument("--media-only", action="store_true", help="Compatibility option for the tunnel launcher.")
    parser.add_argument("--accounts-db", type=Path, help="Use a separate local account database.")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    allowed_files = public_files(root)
    media_paths = tuple(root / name for name in sorted(allowed_files) if private_file(name) and name != MANIFEST_PATH)
    handler = partial(
        RadioHandler, directory=root, relay=ControllerRelay(), allowed_files=allowed_files,
        media_paths=media_paths, accounts=AccountStore(args.accounts_db), attempts=LoginAttempts(),
        pin_attempts=LoginAttempts(),
    )
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
        if args.media_only and args.accounts_db is None:
            start_fu_release_importer(root, allowed_files)
        print(f"Radio VI en http://127.0.0.1:{server.server_port}/", flush=True)
        server.serve_forever()
