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
RECOVERY_LINK_AGE = 60 * 60
RECOVERY_LINK_BASE = "https://impaul17.github.io/radio-vi/#recovery="
PIN_PATTERN = re.compile(r"[0-9]{4}")
LEGACY_PIN_PATTERN = re.compile(r"[0-9]{6,12}")
PIN_MIGRATION_REQUIRED = object()
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
MEDIA_TOKEN_PATTERN = re.compile(r"([0-9a-f]{64})\.([0-9a-f]{64})")
STATION_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
EMPTY_SALT = bytes(16)
EMPTY_HASH = bytes(32)

# A session issued before the PIN migration cannot authorize access on its own.
AUTHENTICATED_ACCOUNT = """
    SELECT accounts.key FROM accounts
    JOIN sessions ON sessions.account = accounts.key
    JOIN account_pin_lengths AS lengths ON lengths.account = accounts.key
        AND lengths.salt = accounts.salt AND lengths.length = 4
    WHERE sessions.digest = ? AND sessions.expires > ?
"""


class CurrentPinMismatch(Exception):
    pass


def username_key(username):
    if not isinstance(username, str) or len(username) > 64:
        raise ValueError("El usuario debe tener entre 1 y 32 caracteres.")
    name = normalize("NFKC", username.strip())
    if not 1 <= len(name) <= 32 or any(not (char.isalnum() or char in "._-") for char in name):
        raise ValueError("Usa entre 1 y 32 letras, números, puntos, guiones o guiones bajos.")
    return name, name.casefold()


def valid_pin(pin):
    return isinstance(pin, str) and PIN_PATTERN.fullmatch(pin) is not None


def valid_legacy_pin(pin):
    return isinstance(pin, str) and LEGACY_PIN_PATTERN.fullmatch(pin) is not None


def pin_hash(pin, salt):
    return pbkdf2_hmac("sha256", pin.encode("ascii"), salt, PIN_ROUNDS)


def new_pin_credentials(pin):
    if not valid_pin(pin):
        raise ValueError("El PIN debe tener 4 cifras.")
    salt = token_bytes(16)
    return salt, pin_hash(pin, salt)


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
                CREATE TABLE IF NOT EXISTS account_aliases (
                    alias TEXT PRIMARY KEY,
                    account TEXT NOT NULL REFERENCES accounts(key) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS station_unlocks (
                    account TEXT NOT NULL REFERENCES accounts(key) ON DELETE CASCADE,
                    station TEXT NOT NULL,
                    PRIMARY KEY (account, station)
                );
                CREATE TABLE IF NOT EXISTS account_pin_lengths (
                    account TEXT PRIMARY KEY REFERENCES accounts(key) ON DELETE CASCADE,
                    salt BLOB NOT NULL,
                    length INTEGER NOT NULL CHECK (length = 4 OR length BETWEEN 6 AND 12)
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    digest BLOB PRIMARY KEY,
                    account TEXT NOT NULL REFERENCES accounts(key) ON DELETE CASCADE,
                    expires INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS sessions_by_account ON sessions(account);
                CREATE TABLE IF NOT EXISTS pin_recoveries (
                    account TEXT PRIMARY KEY REFERENCES accounts(key) ON DELETE CASCADE,
                    digest BLOB NOT NULL UNIQUE,
                    salt BLOB NOT NULL,
                    expires INTEGER NOT NULL
                );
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
        salt, digest = new_pin_credentials(pin)
        with self._connect() as db:
            result = db.execute(
                """
                INSERT INTO accounts (key, username, salt, pin_hash)
                SELECT ?, ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM account_aliases WHERE alias = ?)
                ON CONFLICT(key) DO NOTHING
                """, (key, name, salt, digest, key),
            )
            if not result.rowcount:
                raise ValueError("Ya existe un usuario con ese nombre.")
            self._record_pin_length(db, key, salt, len(pin))

    def list_users(self):
        with self._connect() as db:
            return [row[0] for row in db.execute("SELECT username FROM accounts ORDER BY key")]

    def resolve_key(self, key):
        with self._connect() as db:
            row = db.execute("""
                SELECT account FROM account_aliases WHERE alias = ?
                AND NOT EXISTS (SELECT 1 FROM accounts WHERE key = ?)
            """, (key, key)).fetchone()
        return row[0] if row else key

    def delete_user(self, username):
        _, key = username_key(username)
        with self._connect() as db:
            if not db.execute("DELETE FROM accounts WHERE key = ?", (key,)).rowcount:
                raise ValueError("No se encontró ese usuario.")

    def set_pin(self, username, pin):
        _, key = username_key(username)
        salt, digest = new_pin_credentials(pin)
        with self._connect() as db:
            if not db.execute("UPDATE accounts SET salt = ?, pin_hash = ? WHERE key = ?", (salt, digest, key)).rowcount:
                raise ValueError("No se encontró ese usuario.")
            self._record_pin_length(db, key, salt, len(pin))
            db.execute("DELETE FROM sessions WHERE account = ?", (key,))
            db.execute("DELETE FROM pin_recoveries WHERE account = ?", (key,))

    def create_recovery_link(self, username):
        _, key = username_key(username)
        token = token_urlsafe(32)
        digest = token_digest(token)
        with self._connect() as db:
            created = db.execute("""
                INSERT INTO pin_recoveries (account, digest, salt, expires)
                SELECT key, ?, salt, ? FROM accounts WHERE key = ?
                ON CONFLICT(account) DO UPDATE SET digest = excluded.digest,
                    salt = excluded.salt, expires = excluded.expires
            """, (digest, int(time()) + RECOVERY_LINK_AGE, key))
            if not created.rowcount:
                raise ValueError("No se encontró ese usuario.")
        return RECOVERY_LINK_BASE + token

    def pin_length(self, key, *, default=4):
        with self._connect() as db:
            recorded = db.execute("""
                SELECT lengths.length FROM accounts
                JOIN account_pin_lengths AS lengths ON lengths.account = accounts.key AND lengths.salt = accounts.salt
                WHERE accounts.key = ?
            """, (key,)).fetchone()
        return recorded[0] if recorded else default

    @staticmethod
    def _record_pin_length(db, key, salt, length):
        # A concurrent reset or an older desktop launcher can rotate the salt.
        db.execute("""
            INSERT INTO account_pin_lengths (account, salt, length)
            SELECT key, salt, ? FROM accounts WHERE key = ? AND salt = ?
            ON CONFLICT(account) DO UPDATE SET salt = excluded.salt, length = excluded.length
            WHERE account_pin_lengths.salt != excluded.salt OR account_pin_lengths.length != excluded.length
        """, (length, key, salt))

    def _verified_session_pin(self, token, current_pin):
        digest = token_digest(token)
        if digest is None:
            return None
        with self._connect() as db:
            account = db.execute(f"""
                SELECT key, salt, pin_hash FROM accounts WHERE key = ({AUTHENTICATED_ACCOUNT})
            """, (digest, int(time()))).fetchone()
        if account is None:
            return None
        key, salt, expected = account
        if not (valid_pin(current_pin) or valid_legacy_pin(current_pin)):
            raise CurrentPinMismatch("El PIN actual no es correcto.")
        if not compare_digest(pin_hash(current_pin, salt), expected):
            raise CurrentPinMismatch("El PIN actual no es correcto.")
        return digest, key, salt, expected

    def verify_pin(self, token, current_pin):
        return self._verified_session_pin(token, current_pin) is not None

    def change_pin(self, token, current_pin, new_pin):
        verified = self._verified_session_pin(token, current_pin)
        if verified is None:
            return None
        digest, key, salt, expected = verified
        return self._replace_pin(key, salt, expected, new_pin, session_digest=digest)

    def migrate_pin(self, key, legacy_pin, new_pin):
        if not valid_legacy_pin(legacy_pin):
            return None
        credentials = self._verify_pin(key, legacy_pin)
        if credentials is None:
            return None
        salt, expected = credentials
        return self._replace_pin(key, salt, expected, new_pin)

    def recover_pin(self, token, new_pin):
        digest = token_digest(token)
        if digest is None:
            return None
        with self._connect() as db:
            credentials = db.execute("""
                SELECT accounts.key, accounts.salt, accounts.pin_hash FROM accounts
                JOIN pin_recoveries ON pin_recoveries.account = accounts.key
                    AND pin_recoveries.salt = accounts.salt
                WHERE pin_recoveries.digest = ? AND pin_recoveries.expires > ?
            """, (digest, int(time()))).fetchone()
        if credentials is None:
            return None
        key, salt, expected = credentials
        return self._replace_pin(key, salt, expected, new_pin, recovery_digest=digest)

    def _replace_pin(self, key, salt, expected, new_pin, *, session_digest=None, recovery_digest=None):
        new_salt, new_hash = new_pin_credentials(new_pin)
        new_token = token_urlsafe(32)
        new_digest = token_digest(new_token)
        with self._connect() as db:
            now = int(time())
            # Another PIN change, session revocation or admin reset may have happened during hashing.
            updated = db.execute(f"""
                UPDATE accounts SET salt = ?, pin_hash = ? WHERE key = ? AND salt = ? AND pin_hash = ?
                AND (? IS NULL OR key = ({AUTHENTICATED_ACCOUNT}))
                AND (? IS NULL OR EXISTS (
                    SELECT 1 FROM pin_recoveries WHERE digest = ? AND account = accounts.key
                        AND salt = accounts.salt AND expires > ?
                ))
            """, (new_salt, new_hash, key, salt, expected, session_digest, session_digest, now,
                    recovery_digest, recovery_digest, now))
            if not updated.rowcount:
                return None
            self._record_pin_length(db, key, new_salt, len(new_pin))
            db.execute("DELETE FROM sessions WHERE account = ?", (key,))
            db.execute("DELETE FROM pin_recoveries WHERE account = ?", (key,))
            db.execute(
                "INSERT INTO sessions (digest, account, expires) VALUES (?, ?, ?)",
                (new_digest, key, now + SESSION_AGE),
            )
            return new_token, self._profile(db, new_digest, now)

    def _verify_pin(self, key, pin):
        with self._connect() as db:
            row = db.execute("SELECT salt, pin_hash FROM accounts WHERE key = ?", (key,)).fetchone()
        salt, expected = row or (EMPTY_SALT, EMPTY_HASH)
        return row if compare_digest(pin_hash(pin, salt), expected) else None

    def login(self, key, pin):
        legacy_pin = valid_legacy_pin(pin)
        if not (valid_pin(pin) or legacy_pin):
            return None
        credentials = self._verify_pin(key, pin)
        if credentials is None:
            return None
        salt, expected = credentials
        if legacy_pin:
            with self._connect() as db:
                self._record_pin_length(db, key, salt, len(pin))
            return PIN_MIGRATION_REQUIRED

        token = token_urlsafe(32)
        digest = token_digest(token)
        now = int(time())
        with self._connect() as db:
            db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
            created = db.execute("""
                INSERT INTO sessions (digest, account, expires)
                SELECT ?, key, ? FROM accounts WHERE key = ? AND salt = ? AND pin_hash = ?
            """, (digest, now + SESSION_AGE, key, salt, expected))
            if not created.rowcount:
                return None
            self._record_pin_length(db, key, salt, len(pin))
            profile = self._profile(db, digest, now)
        return token, profile

    def logout(self, token):
        digest = token_digest(token)
        if digest is not None:
            with self._connect() as db:
                db.execute("DELETE FROM sessions WHERE digest = ?", (digest,))

    @staticmethod
    def _profile(db, digest, now):
        result = db.execute(f"""
            SELECT username, stations, key FROM accounts WHERE key = ({AUTHENTICATED_ACCOUNT})
        """, (digest, now)).fetchone()
        if not result:
            return None
        profile = {"username": result[0], "stations": json.loads(result[1])}
        unlocked = db.execute("SELECT station FROM station_unlocks WHERE account = ?", (result[2],))
        profile["unlockedStations"] = [row[0] for row in unlocked]
        return profile

    def unlock_station(self, token, station):
        digest = token_digest(token)
        if digest is None:
            return None
        with self._connect() as db:
            now = int(time())
            result = db.execute(f"""
                INSERT OR IGNORE INTO station_unlocks (account, station)
                SELECT key, ? FROM accounts WHERE key = ({AUTHENTICATED_ACCOUNT})
            """, (station, digest, now))
            if result.rowcount:
                return True
            return False if self._profile(db, digest, now) else None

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

    def allows_media(self, token, required_station=None):
        match = MEDIA_TOKEN_PATTERN.fullmatch(token) if isinstance(token, str) else None
        if not match:
            return False
        digest, signature = (bytes.fromhex(part) for part in match.groups())
        if not compare_digest(self._media_signature(digest), signature):
            return False
        with self._connect() as db:
            profile = self._profile(db, digest, int(time()))
            return profile is not None and (not required_station or required_station in profile["unlockedStations"])

    def save_stations(self, token, stations):
        digest = token_digest(token)
        if digest is None:
            return None
        order = station_order(stations)
        now = int(time())
        with self._connect() as db:
            db.execute(f"""
                UPDATE accounts SET stations = ? WHERE key = ({AUTHENTICATED_ACCOUNT})
            """, (order, digest, now))
            return self._profile(db, digest, now)
