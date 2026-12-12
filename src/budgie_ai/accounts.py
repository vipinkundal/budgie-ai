"""Persistent accounts, email challenges, sessions, and request limits."""

import hashlib
import hmac
import logging
import os
import re
import secrets
import smtplib
import sqlite3
import ssl
from contextlib import closing, contextmanager
from email.message import EmailMessage
from pathlib import Path
from queue import Full, Queue
from threading import BoundedSemaphore, Thread
from time import time
from urllib.parse import urlsplit

SESSION_SECONDS = 7 * 24 * 60 * 60
CHALLENGE_SECONDS = 30 * 60
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
PASSWORD_WORKERS = BoundedSemaphore(1)
SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE,
    salt BLOB NOT NULL, password_hash BLOB NOT NULL,
    signed_up_at INTEGER NOT NULL, verified_at INTEGER
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash BLOB PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id),
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS email_challenges (
    token_hash BLOB PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id),
    purpose TEXT NOT NULL, expires_at INTEGER NOT NULL, UNIQUE(account_id, purpose)
);
CREATE TABLE IF NOT EXISTS limits (
    key TEXT NOT NULL, ends_at INTEGER NOT NULL, requests INTEGER NOT NULL,
    PRIMARY KEY (key, ends_at)
);
CREATE TABLE IF NOT EXISTS cooldowns (
    key TEXT PRIMARY KEY, until INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS downloads (
    id INTEGER PRIMARY KEY, started_at INTEGER NOT NULL, bytes INTEGER NOT NULL,
    completed_at INTEGER
);
CREATE TABLE IF NOT EXISTS approved_uploads (
    id TEXT PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id),
    bytes INTEGER NOT NULL, sha256 TEXT NOT NULL, approved_at INTEGER NOT NULL
);
"""


class AccountError(ValueError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def email_address(value: str) -> str:
    if not isinstance(value, str) or len(value) > 254 or not value.isascii():
        raise AccountError(400, "Enter a valid email address.")
    local, at, domain = value.strip().rpartition("@")
    if not at or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}", local) or not re.fullmatch(
        r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", domain
    ):
        raise AccountError(400, "Enter a valid email address.")
    return f"{local}@{domain.lower()}"


def password_hash(password: str, salt: bytes, *, registration: bool = False) -> bytes:
    if not isinstance(password, str) or not (15 if registration else 1) <= len(password) <= 128:
        raise AccountError(400, "Use a password between 15 and 128 characters.")
    if not PASSWORD_WORKERS.acquire(blocking=False):
        raise AccountError(429, "Too many requests. Please try again shortly.")
    try:
        return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2)
    finally:
        PASSWORD_WORKERS.release()


def token_hash(token: str) -> bytes:
    if not TOKEN.fullmatch(token):
        raise AccountError(401, "Please sign in again or request a new email link.")
    return hashlib.sha256(token.encode("ascii")).digest()


class Accounts:
    def __init__(self, path: Path, mail):
        self.path = path
        self.mail = mail
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            yield db

    def limit(self, key: str, count: int, seconds: int) -> None:
        now = int(time())
        ends_at = now - now % seconds + seconds
        with self.connect() as db:
            db.execute("DELETE FROM limits WHERE ends_at <= ?", (now,))
            requests = db.execute(
                """INSERT INTO limits VALUES (?, ?, 1)
                   ON CONFLICT (key, ends_at) DO UPDATE SET requests = min(requests + 1, ?)
                   RETURNING requests""", (key, ends_at, count + 1),
            ).fetchone()[0]
        if requests > count:
            raise AccountError(429, "Too many requests. Please try again later.")

    def lookup(self, address: str):
        with self.connect() as db:
            return db.execute("SELECT * FROM accounts WHERE email = ?", (address,)).fetchone()

    def cooldown(self, key: str, seconds: int) -> None:
        now = int(time())
        with self.connect() as db:
            db.execute("DELETE FROM cooldowns WHERE until <= ?", (now,))
            granted = db.execute("INSERT OR IGNORE INTO cooldowns VALUES (?, ?)", (key, now + seconds)).rowcount
        if not granted:
            raise AccountError(429, "Wait a minute before requesting another email.")

    def register(self, address: str, password: str) -> None:
        salt = secrets.token_bytes(16)
        digest = password_hash(password, salt, registration=True)
        with self.connect() as db:
            row = db.execute(
                "INSERT INTO accounts (email, salt, password_hash, signed_up_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (email) DO NOTHING RETURNING *", (address, salt, digest, int(time())),
            ).fetchone()
        if row:
            self.send_challenge(row, "verify")

    def challenge_for(self, address: str, purpose: str) -> None:
        row = self.lookup(address)
        if row and (purpose == "reset" or row["verified_at"] is None):
            self.send_challenge(row, purpose)

    def send_challenge(self, account, purpose: str) -> None:
        token = secrets.token_urlsafe(32)
        digest = token_hash(token)
        with self.connect() as db:
            db.execute(
                """INSERT INTO email_challenges VALUES (?, ?, ?, ?)
                   ON CONFLICT (account_id, purpose) DO UPDATE SET
                   token_hash=excluded.token_hash, expires_at=excluded.expires_at""",
                (digest, account["id"], purpose, int(time()) + CHALLENGE_SECONDS),
            )
        try:
            self.mail(account["email"], purpose, token)
        except (OSError, smtplib.SMTPException) as error:
            with self.connect() as db:
                db.execute("DELETE FROM email_challenges WHERE token_hash = ?", (digest,))
            raise AccountError(503, "Email delivery is temporarily unavailable.") from error

    def login(self, address: str, password: str) -> dict:
        account = self.lookup(address)
        digest = password_hash(password, account["salt"] if account else bytes(16))
        if not hmac.compare_digest(digest, account["password_hash"] if account else bytes(64)) or account is None:
            raise AccountError(401, "Email or password is incorrect.")
        token = secrets.token_urlsafe(32)
        now = int(time())
        with self.connect() as db:
            db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            # A concurrent password reset must prevent creation of a session with the old password.
            created = db.execute(
                """INSERT INTO sessions SELECT ?, id, ? FROM accounts
                   WHERE id = ? AND password_hash = ?""",
                (token_hash(token), now + SESSION_SECONDS, account["id"], digest),
            ).rowcount
        if not created:
            raise AccountError(401, "Email or password is incorrect.")
        return {"token": token, "verified": account["verified_at"] is not None}

    def session(self, token: str, *, verified: bool = False):
        with self.connect() as db:
            row = db.execute(
                "SELECT accounts.* FROM sessions JOIN accounts ON accounts.id = sessions.account_id "
                "WHERE token_hash = ? AND expires_at > ?", (token_hash(token), int(time())),
            ).fetchone()
        if row is None:
            raise AccountError(401, "Please sign in again.")
        if verified and row["verified_at"] is None:
            raise AccountError(403, "Verify your email before uploading.")
        return row

    def logout(self, token: str) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))

    def finish_challenge(self, purpose: str, token: str, password: str) -> None:
        digest = token_hash(token)
        now = int(time())
        with self.connect() as db:
            account = db.execute(
                """SELECT accounts.* FROM email_challenges JOIN accounts ON accounts.id = account_id
                   WHERE token_hash = ? AND purpose = ? AND expires_at > ?""", (digest, purpose, now),
            ).fetchone()
        if account is None:
            raise AccountError(400, "This link is invalid or expired. Request a new email.")
        salt = account["salt"] if purpose == "verify" else secrets.token_bytes(16)
        new_hash = password_hash(password, salt, registration=purpose == "reset")
        if purpose == "verify" and not hmac.compare_digest(account["password_hash"], new_hash):
            raise AccountError(401, "The account password is incorrect.")
        with self.connect() as db:
            consumed = db.execute(
                "DELETE FROM email_challenges WHERE token_hash = ? AND expires_at > ?", (digest, int(time())),
            ).rowcount
            if not consumed:
                raise AccountError(400, "This link is invalid or expired. Request a new email.")
            if purpose == "verify":
                db.execute("UPDATE accounts SET verified_at = ? WHERE id = ?", (now, account["id"]))
            else:
                db.execute("UPDATE accounts SET salt = ?, password_hash = ?, verified_at = coalesce(verified_at, ?) "
                           "WHERE id = ?", (salt, new_hash, now, account["id"]))
                db.execute("DELETE FROM sessions WHERE account_id = ?", (account["id"],))
                db.execute("DELETE FROM email_challenges WHERE account_id = ?", (account["id"],))


class SmtpMail:
    def __init__(self):
        self.origin = os.getenv("BUDGIE_PUBLIC_ORIGIN", "").rstrip("/")
        self.host = os.getenv("BUDGIE_SMTP_HOST", "")
        self.sender = os.getenv("BUDGIE_SMTP_FROM", "")
        self.user = os.getenv("BUDGIE_SMTP_USER", "")
        self.password = os.getenv("BUDGIE_SMTP_PASSWORD", "")
        self.port = int(os.getenv("BUDGIE_SMTP_PORT", "465"))
        parts = urlsplit(self.origin)
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.path or (
            parts.query or parts.fragment
        ):
            raise ValueError("Set BUDGIE_PUBLIC_ORIGIN to the public HTTPS origin")
        if not all((self.host, self.sender, self.user, self.password)):
            raise ValueError("Configure BudgieAI SMTP host, sender, user, and password")
        self.queue = Queue(maxsize=16)
        Thread(target=self.deliver, daemon=True).start()

    def __call__(self, address: str, purpose: str, token: str) -> None:
        try:
            self.queue.put_nowait((address, purpose, token))
        except Full:
            logging.warning("BudgieAI email queue full")

    def deliver(self) -> None:
        while True:
            try:
                self.send(*self.queue.get())
            except (OSError, smtplib.SMTPException, ValueError):
                logging.warning("BudgieAI email could not be delivered")

    def send(self, address: str, purpose: str, token: str) -> None:
        message = EmailMessage()
        message["From"], message["To"] = self.sender, address
        message["Subject"] = "Verify your BudgieAI email" if purpose == "verify" else "Reset your BudgieAI password"
        url = f"{self.origin}/{purpose}#{token}"
        message.set_content(f"Open this link within 30 minutes to continue:\n\n{url}\n\n"
                            "If you did not request this email, you can ignore it.")
        with smtplib.SMTP_SSL(self.host, self.port, timeout=8, context=ssl.create_default_context()) as client:
            client.login(self.user, self.password)
            refused = client.send_message(message)
            if refused:
                raise smtplib.SMTPRecipientsRefused(refused)
