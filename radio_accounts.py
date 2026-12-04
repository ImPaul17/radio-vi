"""Local account storage shared by the radio server and the desktop panel."""

from contextlib import contextmanager
from hashlib import pbkdf2_hmac, sha256
from hmac import digest as hmac_digest
import json
import os
from pathlib import Path
import re
from secrets import compare_digest, token_bytes, token_urlsafe
import sqlite3
from time import time
from unicodedata import normalize


PIN_ROUNDS = 600_000
SESSION_AGE = 7 * 24 * 60 * 60
PIN_PATTERN = re.compile(r"[0-9]{6,12}")
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
MEDIA_TOKEN_PATTERN = re.compile(r"([0-9a-f]{64})\.([0-9a-f]{64})")
STATION_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
EMPTY_SALT = bytes(16)
EMPTY_HASH = bytes(32)


class CurrentPinMismatch(Exception):
    pass


def username_key(username):
    if not isinstance(username, str) or len(username) > 64:
        raise ValueError("El usuario debe tener entre 1 y 32 caracteres.")
    name = normalize("NFKC", username.strip())
    if not 1 <= len(name) <= 32 or any(not (char.isalnum() or char in "._-") for char in name):
        raise ValueError("Usa entre 1 y 32 letras, números, puntos, guiones o guiones bajos.")
    return name, name.casefold()


def pin_hash(pin, salt):
    if not isinstance(pin, str) or not PIN_PATTERN.fullmatch(pin):
        raise ValueError("El PIN debe tener entre 6 y 12 dígitos.")
    return pbkdf2_hmac("sha256", pin.encode("ascii"), salt, PIN_ROUNDS)


def token_digest(token):
    if isinstance(token, str) and TOKEN_PATTERN.fullmatch(token):
        return sha256(token.encode("ascii")).digest()
    return None


def station_order(stations):
    if not isinstance(stations, list) or len(stations) > 128 or any(
        not isinstance(station, str) or not STATION_PATTERN.fullmatch(station) for station in stations
    ):
        raise ValueError("La lista de emisoras no es válida.")
    if len(set(stations)) != len(stations):
        raise ValueError("Cada emisora puede aparecer una sola vez.")
    return json.dumps(stations, separators=(",", ":"))


class AccountStore:
    def __init__(self, path=None):
        local_appdata = os.environ.get("LOCALAPPDATA")
        state = Path(local_appdata) / "Radio VI" if local_appdata else Path.home() / ".radio-vi"
        self.path = Path(path) if path is not None else state / "accounts.sqlite3"
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS accounts (
                    key TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    salt BLOB NOT NULL,
                    pin_hash BLOB NOT NULL,
                    stations TEXT NOT NULL DEFAULT '[]'
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    digest BLOB PRIMARY KEY,
                    account TEXT NOT NULL REFERENCES accounts(key) ON DELETE CASCADE,
                    expires INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS sessions_by_account ON sessions(account);
                CREATE TABLE IF NOT EXISTS media_key (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    secret BLOB NOT NULL
                );
            """)
            db.execute("INSERT OR IGNORE INTO media_key (id, secret) VALUES (1, ?)", (token_bytes(32),))
            self._media_key = db.execute("SELECT secret FROM media_key WHERE id = 1").fetchone()[0]
        if os.name == "posix":
            self.path.chmod(0o600)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db
        finally:
            db.close()

    def create_user(self, username, pin):
        name, key = username_key(username)
        salt = token_bytes(16)
        digest = pin_hash(pin, salt)
        with self._connect() as db:
            result = db.execute(
                "INSERT INTO accounts (key, username, salt, pin_hash) VALUES (?, ?, ?, ?) ON CONFLICT(key) DO NOTHING",
                (key, name, salt, digest),
            )
            if not result.rowcount:
                raise ValueError("Ya existe un usuario con ese nombre.")

    def list_users(self):
        with self._connect() as db:
            return [row[0] for row in db.execute("SELECT username FROM accounts ORDER BY key")]

    def delete_user(self, username):
        _, key = username_key(username)
        with self._connect() as db:
            if not db.execute("DELETE FROM accounts WHERE key = ?", (key,)).rowcount:
                raise ValueError("No se encontró ese usuario.")

    def set_pin(self, username, pin):
        _, key = username_key(username)
        salt = token_bytes(16)
        digest = pin_hash(pin, salt)
        with self._connect() as db:
            if not db.execute("UPDATE accounts SET salt = ?, pin_hash = ? WHERE key = ?", (salt, digest, key)).rowcount:
                raise ValueError("No se encontró ese usuario.")
            db.execute("DELETE FROM sessions WHERE account = ?", (key,))

    def change_pin(self, token, current_pin, new_pin):
        digest = token_digest(token)
        if digest is None:
            return None
        with self._connect() as db:
            account = db.execute("""
                SELECT accounts.key, accounts.salt, accounts.pin_hash FROM accounts
                JOIN sessions ON sessions.account = accounts.key
                WHERE sessions.digest = ? AND sessions.expires > ?
            """, (digest, int(time()))).fetchone()
        if account is None:
            return None
        key, salt, expected = account
        if not compare_digest(pin_hash(current_pin, salt), expected):
            raise CurrentPinMismatch("El PIN actual no es correcto.")

        new_salt = token_bytes(16)
        new_hash = pin_hash(new_pin, new_salt)
        new_token = token_urlsafe(32)
        new_digest = token_digest(new_token)
        with self._connect() as db:
            now = int(time())
            # Another PIN change, session revocation or admin reset may have happened during hashing.
            updated = db.execute("""
                UPDATE accounts SET salt = ?, pin_hash = ? WHERE key = ? AND salt = ? AND pin_hash = ?
                AND EXISTS (SELECT 1 FROM sessions WHERE digest = ? AND account = accounts.key AND expires > ?)
            """, (new_salt, new_hash, key, salt, expected, digest, now))
            if not updated.rowcount:
                return None
            db.execute("DELETE FROM sessions WHERE account = ?", (key,))
            db.execute(
                "INSERT INTO sessions (digest, account, expires) VALUES (?, ?, ?)",
                (new_digest, key, now + SESSION_AGE),
            )
            return new_token, self._profile(db, new_digest, now)

    def login(self, key, pin):
        with self._connect() as db:
            row = db.execute("SELECT salt, pin_hash FROM accounts WHERE key = ?", (key,)).fetchone()
        salt, expected = row or (EMPTY_SALT, EMPTY_HASH)
        matches = compare_digest(pin_hash(pin, salt), expected)
        if not matches or row is None:
            return None

        token = token_urlsafe(32)
        now = int(time())
        with self._connect() as db:
            db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
            created = db.execute("""
                INSERT INTO sessions (digest, account, expires)
                SELECT ?, key, ? FROM accounts WHERE key = ? AND salt = ? AND pin_hash = ?
            """, (token_digest(token), now + SESSION_AGE, key, salt, expected))
            if not created.rowcount:
                return None
            profile = self._profile(db, token_digest(token), now)
        return token, profile

    def logout(self, token):
        digest = token_digest(token)
        if digest is not None:
            with self._connect() as db:
                db.execute("DELETE FROM sessions WHERE digest = ?", (digest,))

    @staticmethod
    def _profile(db, digest, now):
        result = db.execute("""
            SELECT accounts.username, accounts.stations FROM accounts
            JOIN sessions ON sessions.account = accounts.key
            WHERE sessions.digest = ? AND sessions.expires > ?
        """, (digest, now)).fetchone()
        return {"username": result[0], "stations": json.loads(result[1])} if result else None

    def profile(self, token):
        digest = token_digest(token)
        if digest is None:
            return None
        with self._connect() as db:
            return self._profile(db, digest, int(time()))

    def _media_signature(self, digest):
        return hmac_digest(self._media_key, b"radio-vi-media\x00" + digest, "sha256")

    def media_token(self, session_token):
        digest = token_digest(session_token)
        if digest is not None:
            return f"{digest.hex()}.{self._media_signature(digest).hex()}"

    def allows_media(self, token):
        match = MEDIA_TOKEN_PATTERN.fullmatch(token) if isinstance(token, str) else None
        if not match:
            return False
        digest, signature = (bytes.fromhex(part) for part in match.groups())
        if not compare_digest(self._media_signature(digest), signature):
            return False
        with self._connect() as db:
            return db.execute(
                "SELECT 1 FROM sessions WHERE digest = ? AND expires > ?", (digest, int(time())),
            ).fetchone() is not None

    def save_stations(self, token, stations):
        digest = token_digest(token)
        if digest is None:
            return None
        order = station_order(stations)
        now = int(time())
        with self._connect() as db:
            db.execute("""
                UPDATE accounts SET stations = ? WHERE key = (
                    SELECT account FROM sessions WHERE digest = ? AND expires > ?
                )
            """, (order, digest, now))
            return self._profile(db, digest, now)
