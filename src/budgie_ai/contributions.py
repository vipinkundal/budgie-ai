"""Receive opted-in Android recordings and preserve their originals for review."""

import hashlib
import hmac
import json
import math
import os
import re
import shutil
import subprocess
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

DEFAULT_INBOX = Path("data/contributions")
CONSENT_VERSION = "training-v1"
MAX_BYTES = 128 * 1024 * 1024
MAX_DURATION = 62  # Allow muxer overhead for CameraX's 60-second stop.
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


class ContributionHandler(BaseHTTPRequestHandler):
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
        auth = self.headers.get("Authorization", "").encode("latin-1")
        if not hmac.compare_digest(auth, self.server.authorization):
            self.reply(HTTPStatus.UNAUTHORIZED, {"error": "Invalid contribution code"})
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

        try:
            status, result = self.store(identifier, length)
        except TimeoutError:
            status, result = HTTPStatus.REQUEST_TIMEOUT, {"error": "Upload timed out"}
        except ValueError as error:
            status, result = HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(error)}
        except OSError:
            self.log_error("Could not store contribution")
            status, result = HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Storage unavailable"}
        self.reply(status, result)

    def store(self, identifier: str, length: int) -> tuple[HTTPStatus, dict]:
        target = self.server.inbox / identifier
        with TemporaryDirectory(prefix=".upload-", dir=self.server.inbox) as temporary:
            staged = Path(temporary) / identifier
            staged.mkdir()
            video = staged / "original.mp4"
            digest = hashlib.sha256()
            remaining = length
            with video.open("wb") as stream:
                while remaining:
                    block = self.rfile.read(min(remaining, 64 * 1024))
                    if not block:
                        raise ValueError("Incomplete upload")
                    stream.write(block)
                    digest.update(block)
                    remaining -= len(block)
            sha256 = digest.hexdigest()
            receipt = {"contribution_id": identifier}
            if target.exists():
                prior = json.loads((target / "receipt.json").read_text(encoding="utf-8"))
                if prior["sha256"] == sha256 and (target / "original.mp4").is_file():
                    return HTTPStatus.OK, receipt
                return HTTPStatus.CONFLICT, {"error": "A different recording already uses this ID"}
            duration = video_duration(self.server.probe, video)
            metadata = {**receipt, "sha256": sha256, "bytes": length, "duration_seconds": duration,
                        "received_at": datetime.now(UTC).isoformat(), "consent_version": CONSENT_VERSION}
            (staged / "receipt.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
            staged.rename(target)
        return HTTPStatus.CREATED, receipt


class ContributionServer(HTTPServer):
    def __init__(self, port: int, inbox: Path, code: str, *, bind: str = "127.0.0.1"):
        if not code or not re.fullmatch(r"[A-Za-z0-9_-]{24,128}", code):
            raise ValueError("Set BUDGIE_CONTRIBUTION_CODE to a random URL-safe token of 24–128 characters")
        probe = shutil.which("ffprobe")
        if probe is None:
            raise ValueError("Install FFmpeg with ffprobe on PATH")
        self.inbox = inbox.resolve()
        self.inbox.mkdir(parents=True, exist_ok=True)
        self.probe = probe
        self.authorization = f"Bearer {code}".encode("ascii")
        super().__init__((bind, port), ContributionHandler)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(20)
        return connection, address


def serve_uploads(inbox: Path, port: int, bind: str) -> None:
    with ContributionServer(port, inbox, os.environ.get("BUDGIE_CONTRIBUTION_CODE", ""), bind=bind) as server:
        print(f"Contribution inbox listening on {bind}:{server.server_port}", flush=True)
        server.serve_forever()
