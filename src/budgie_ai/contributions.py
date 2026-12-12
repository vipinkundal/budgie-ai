"""Receive opted-in Android recordings and preserve their originals for review."""

import hashlib
import json
import logging
import math
import re
import shutil
import sqlite3
import subprocess
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from time import monotonic, time
from uuid import UUID

from filelock import FileLock

from .account_http import AccountRoutes
from .accounts import AccountError, Accounts, SmtpMail

DEFAULT_INBOX = Path("data/contributions")
CONSENT_VERSION = "training-v1"
MAX_BYTES = 128 * 1024 * 1024
MAX_DURATION = 62  # Allow muxer overhead for CameraX's 60-second stop.
REVIEW_SECONDS = 24 * 60 * 60
MAX_PENDING = 20
ROUTE = re.compile(r"/v1/contributions/([0-9a-f-]{36})")
MOV_INPUT = ["-f", "mov", "-protocol_whitelist", "file", "-enable_drefs", "0"]


def contribution_id(value: str) -> str:
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("Use a canonical contribution UUID")
    return value


def video_duration(probe: str, path: Path) -> float:
    try:
        result = subprocess.run(
            [probe, "-v", "error", *MOV_INPUT, "-show_entries",
             "format=duration:stream=codec_name,codec_type:stream_disposition=attached_pic",
             "-of", "json", str(path)],
            capture_output=True, check=True, timeout=15,
        )
        info = json.loads(result.stdout)
        duration = float(info["format"]["duration"])
        tracks = {(track["codec_type"], track["codec_name"]) for track in info["streams"]
                  if not track.get("disposition", {}).get("attached_pic")}
    except (subprocess.SubprocessError, ValueError, KeyError) as error:
        raise ValueError("The uploaded file could not be read as video with sound") from error
    if not math.isfinite(duration) or not 0 < duration <= MAX_DURATION:
        raise ValueError("The recording must be about 60 seconds or shorter")
    if not {("video", "h264"), ("audio", "aac")} <= tracks:
        raise ValueError("The recording must contain H.264 video and AAC sound")
    return duration


class ContributionHandler(AccountRoutes, BaseHTTPRequestHandler):
    def log_request(self, code="-", size="-") -> None:
        self.log_message("%s %s", self.command, code)

    def reply(self, status: HTTPStatus, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if "contribution_id" in payload:
            self.send_header("X-Budgie-Contribution-Id", payload["contribution_id"])
        self.end_headers()
        self.wfile.write(body)

    def do_PUT(self) -> None:
        match = ROUTE.fullmatch(self.path)
        try:
            identifier = contribution_id(match[1]) if match else None
        except ValueError:
            identifier = None
        if identifier is None:
            self.reply(HTTPStatus.NOT_FOUND, {"error": "Unknown upload path"})
            return
        try:
            self.limit_ip("upload", 25, 3600)
            account = self.server.accounts.session(self.bearer(), verified=True)
        except AccountError as error:
            self.reply(error.status, {"error": str(error)})
            return
        except sqlite3.Error:
            self.reply(503, {"error": "BudgieAI is temporarily unavailable."})
            return
        if self.headers.get("X-Budgie-Consent") != CONSENT_VERSION:
            self.reply(HTTPStatus.BAD_REQUEST, {"error": "Training consent required"})
            return
        if self.headers.get_content_type() != "video/mp4" or self.headers.get("Transfer-Encoding"):
            self.reply(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Send a fixed-length video/mp4 body"})
            return
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
            self.reply(HTTPStatus.LENGTH_REQUIRED, {"error": "Content-Length required"})
            return
        length = int(lengths[0])
        if not 0 < length <= MAX_BYTES:
            self.reply(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Invalid recording size"})
            return

        if not self.server.upload_slots.acquire(blocking=False):
            self.reply(429, {"error": "Uploads are busy. Try again shortly."})
            return
        try:
            self.server.accounts.limit(f"upload:account:{account['id']}", 5, 3600)
            status, result = self.store(identifier, length, account["id"])
        except AccountError as error:
            status, result = error.status, {"error": str(error)}
        except TimeoutError:
            status, result = HTTPStatus.REQUEST_TIMEOUT, {"error": "Upload timed out"}
        except ValueError as error:
            status, result = HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(error)}
        except (OSError, sqlite3.Error):
            self.log_error("Could not store contribution")
            status, result = HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Storage unavailable"}
        finally:
            self.server.upload_slots.release()
        self.reply(status, result)

    def contribution_status(self) -> None:
        match = ROUTE.fullmatch(self.path)
        if not match:
            self.reply(404, {"error": "Unknown route."})
            return
        self.limit_ip("upload-status", 90, 60)
        account = self.server.accounts.session(self.bearer(), verified=True)
        state = self.server.review.state(match[1], account["id"])
        self.reply(200 if state else 404, {"state": state or "unavailable"})

    def store(self, identifier: str, length: int, owner: int) -> tuple[HTTPStatus, dict]:
        review = self.server.review
        target = review.pending / identifier
        with TemporaryDirectory(prefix=".upload-", dir=review.pending) as temporary:
            staged = Path(temporary) / identifier
            staged.mkdir()
            video = staged / "original.mp4"
            digest = hashlib.sha256()
            remaining = length
            deadline = monotonic() + 120
            with video.open("wb") as stream:
                while remaining:
                    if monotonic() > deadline:
                        raise TimeoutError
                    block = self.rfile.read1(min(remaining, 64 * 1024))
                    if not block:
                        raise ValueError("Incomplete upload")
                    stream.write(block)
                    digest.update(block)
                    remaining -= len(block)
            sha256 = digest.hexdigest()
            receipt = {"contribution_id": identifier}
            duration = video_duration(self.server.probe, video)
            metadata = {**receipt, "sha256": sha256, "bytes": length, "duration_seconds": duration,
                        "received_at": datetime.now(UTC).isoformat(), "consent_version": CONSENT_VERSION,
                        "owner": owner, "expires": int(time()) + REVIEW_SECONDS}
            (staged / "receipt.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
            with review.lock:
                for folder, state in ((review.inbox / identifier, "approved"), (target, "pending")):
                    if not folder.exists():
                        continue
                    prior = review.receipt(folder)
                    if (prior.get("owner"), prior.get("sha256")) == (owner, sha256):
                        return (200 if state == "approved" else 202), {**receipt, "state": state}
                    return 409, {"error": "This recording ID is already in use."}
                if sum(path.is_dir() and not path.name.startswith(".") for path in review.pending.iterdir()) >= MAX_PENDING:
                    return 429, {"error": "The review queue is full. Try again later."}
                staged.rename(target)
        return HTTPStatus.ACCEPTED, {**receipt, "state": "pending"}


class ReviewQueue:
    def __init__(self, inbox: Path, pending: Path, accounts: Accounts):
        self.inbox = inbox.resolve()
        self.pending = pending.resolve()
        self.pending.mkdir(parents=True, exist_ok=True)
        self.accounts = accounts
        self.lock = FileLock(self.inbox / ".review.lock")

    @staticmethod
    def receipt(folder: Path) -> dict:
        return json.loads((folder / "receipt.json").read_text(encoding="utf-8"))

    def state(self, identifier: str, owner: int) -> str | None:
        with self.lock, self.accounts.connect() as db:
            if db.execute("SELECT 1 FROM approved_uploads WHERE id = ? AND account_id = ?",
                          (identifier, owner)).fetchone():
                return "approved"
            folder = self.pending / identifier
            if folder.is_dir():
                receipt = self.receipt(folder)
                if receipt["owner"] == owner and receipt["expires"] > time():
                    return "pending"
        return None

    def expire(self) -> None:
        with self.lock:
            for folder in self.pending.iterdir():
                if folder.is_dir() and not folder.name.startswith(".") and self.receipt(folder)["expires"] <= time():
                    shutil.rmtree(folder)

    def restore_approvals(self) -> None:
        # Recover a published approval if the process stopped before committing its database row.
        with self.lock, self.accounts.connect() as db:
            for folder in self.inbox.iterdir():
                if folder.is_dir() and ROUTE.fullmatch(f"/v1/contributions/{folder.name}"):
                    receipt = self.receipt(folder)
                    if "approved_at" in receipt:
                        self.record_approval(db, receipt)

    @staticmethod
    def record_approval(db, receipt: dict) -> None:
        db.execute("INSERT OR IGNORE INTO approved_uploads VALUES (?, ?, ?, ?, ?)",
                   (receipt["contribution_id"], receipt["owner"], receipt["bytes"],
                    receipt["sha256"], receipt["approved_at"]))

    def decide(self, identifier: str, approve: bool) -> None:
        identifier = contribution_id(identifier)
        with self.lock:
            pending = self.pending / identifier
            receipt = self.receipt(pending)
            if receipt["expires"] <= time():
                raise ValueError("This recording has expired")
            if approve:
                target = self.inbox / identifier
                if not target.exists():
                    with TemporaryDirectory(prefix=".approval-", dir=self.inbox) as temporary:
                        staged = Path(temporary) / identifier
                        staged.mkdir()
                        shutil.copyfile(pending / "original.mp4", staged / "original.mp4")
                        saved = {key: value for key, value in receipt.items() if key != "expires"}
                        saved["approved_at"] = int(time())
                        (staged / "receipt.json").write_text(json.dumps(saved, indent=2) + "\n", encoding="utf-8")
                        staged.rename(target)
                saved = self.receipt(target)
                if (saved.get("sha256"), saved.get("owner")) != (receipt["sha256"], receipt["owner"]):
                    raise ValueError("Approved recording does not match the pending file")
                with self.accounts.connect() as db:
                    self.record_approval(db, saved)
            shutil.rmtree(pending)


class ContributionServer(ThreadingHTTPServer):
    def __init__(self, port: int, inbox: Path, mail, *, bind: str = "127.0.0.1",
                 pending: Path | None = None, apk: Path | None = None, trust_proxy: bool = False):
        probe = shutil.which("ffprobe")
        if probe is None:
            raise ValueError("Install FFmpeg with ffprobe on PATH")
        self.inbox = inbox.resolve()
        self.inbox.mkdir(parents=True, exist_ok=True)
        self.probe = probe
        self.accounts = Accounts(self.inbox / "accounts.sqlite", mail)
        self.review = ReviewQueue(self.inbox, pending or self.inbox / ".pending", self.accounts)
        self.review.restore_approvals()
        self.apk = apk
        self.trust_proxy = trust_proxy
        self.workers = BoundedSemaphore(12)
        self.upload_slots = BoundedSemaphore(2)
        self.download_slots = BoundedSemaphore(2)
        self.next_cleanup = 0
        super().__init__((bind, port), ContributionHandler)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(20)
        return connection, address

    def process_request(self, request, client_address):
        if not self.workers.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.workers.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.workers.release()

    def service_actions(self):
        if monotonic() >= self.next_cleanup:
            self.next_cleanup = monotonic() + 60
            try:
                self.review.expire()
            except (OSError, ValueError):
                logging.warning("A pending BudgieAI contribution could not be cleaned up")


def serve_uploads(inbox: Path, port: int, bind: str, pending: Path | None, apk: Path | None,
                  trust_proxy: bool) -> None:
    with ContributionServer(port, inbox, SmtpMail(), bind=bind, pending=pending, apk=apk,
                            trust_proxy=trust_proxy) as server:
        print(f"Contribution inbox listening on {bind}:{server.server_port}", flush=True)
        server.serve_forever()
