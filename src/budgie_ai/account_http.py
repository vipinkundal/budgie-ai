"""HTTP routes for account forms, email confirmation, and APK downloads."""

import base64
import hashlib
import html
import json
import re
import shutil
import sqlite3
from http import HTTPStatus
from os import fstat
from time import time
from urllib.parse import parse_qs, urlsplit

from .accounts import AccountError, TOKEN, email_address

AUTH_ROUTES = {
    "/v1/signup": (8, 3600),
    "/v1/login": (20, 300),
    "/v1/resend": (3, 3600),
    "/v1/password-reset": (3, 3600),
}
READ_EMAIL_LINK = """
const token = location.hash.slice(1);
if (/^[A-Za-z0-9_-]{43}$/.test(token)) {
    document.querySelector("input[name=token]").value = token;
    document.querySelector("button").disabled = false;
    history.replaceState(null, "", location.pathname);
}
""".strip()


class AccountRoutes:
    def bearer(self) -> str:
        prefix, _, value = self.headers.get("Authorization", "").partition(" ")
        if prefix.lower() != "bearer":
            raise AccountError(401, "Sign in to BudgieAI first.")
        return value

    def limit_ip(self, route: str, count: int, seconds: int) -> None:
        address = self.headers.get("X-Budgie-Client-IP", "") if self.server.trust_proxy else ""
        address = address or self.client_address[0]
        key = hashlib.sha256(address.encode("ascii", errors="replace")).hexdigest()
        self.server.accounts.limit(f"{route}:ip:{key}", count, seconds)

    def read_form(self, media_type: str) -> bytes:
        values = self.headers.get_all("Content-Length", [])
        if len(values) != 1 or not re.fullmatch(r"[0-9]{1,5}", values[0]) or not 0 < int(values[0]) <= 4096:
            raise AccountError(400, "Invalid request length.")
        if self.headers.get_content_type() != media_type or self.headers.get("Transfer-Encoding"):
            raise AccountError(415, "Invalid form content type.")
        return self.rfile.read(int(values[0]))

    def do_POST(self) -> None:
        try:
            if self.path in {"/verify", "/reset"}:
                self.limit_ip(self.path, 12, 300)
                fields = parse_qs(self.read_form("application/x-www-form-urlencoded").decode("ascii"))
                token = fields.get("token", [""])[0]
                password = fields.get("password", [""])[0]
                if TOKEN.fullmatch(token):
                    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
                    self.server.accounts.limit(f"email-link:{digest}", 8, 300)
                self.server.accounts.finish_challenge(self.path[1:], token, password)
                self.html_page(200, "All set", "<p>Return to the BudgieAI Android app to continue.</p>")
            elif self.path == "/v1/logout":
                self.read_form("application/json")
                self.server.accounts.logout(self.bearer())
                self.reply(200, {})
            elif self.path in AUTH_ROUTES:
                self.handle_account_post()
            else:
                self.reply(404, {"error": "Unknown route."})
        except AccountError as error:
            if self.path in {"/verify", "/reset"} and error.status != 429:
                self.email_form(self.path[1:], locals().get("token", ""), str(error))
            else:
                self.reply(error.status, {"error": str(error)})
        except (UnicodeError, json.JSONDecodeError):
            self.reply(400, {"error": "Invalid form data."})
        except sqlite3.Error:
            self.reply(503, {"error": "BudgieAI is temporarily unavailable."})

    def handle_account_post(self):
        count, window = AUTH_ROUTES[self.path]
        self.limit_ip(self.path, count * 3, window)
        payload = json.loads(self.read_form("application/json"))
        if not isinstance(payload, dict):
            raise AccountError(400, "Invalid account details.")
        address = email_address(payload.get("email", ""))
        key = hashlib.sha256(address.casefold().encode("ascii")).hexdigest()
        self.server.accounts.limit(f"{self.path}:email:{key}", count, window)
        if self.path == "/v1/login":
            self.reply(200, self.server.accounts.login(address, payload.get("password", "")))
            return
        self.server.accounts.limit("email:global", 35, 3600)
        self.server.accounts.cooldown(f"email-send:{key}", 60)
        if self.path == "/v1/signup":
            self.server.accounts.register(address, payload.get("password", ""))
        else:
            purpose = "verify" if self.path == "/v1/resend" else "reset"
            self.server.accounts.challenge_for(address, purpose)
        self.reply(202, {"message": "Check your inbox for the next step."})

    def do_GET(self) -> None:
        try:
            parts = urlsplit(self.path)
            if parts.path in {"/verify", "/reset"}:
                self.limit_ip(parts.path, 40, 300)
                self.email_form(parts.path[1:], "")
            elif self.path == "/v1/account":
                self.limit_ip(self.path, 90, 60)
                account = self.server.accounts.session(self.bearer())
                self.reply(200, {"verified": account["verified_at"] is not None})
            elif self.path == "/internal/upload-authorize":
                self.server.accounts.session(self.bearer(), verified=True)
                self.reply(200, {})
            elif self.path == "/download/budgie-ai.apk":
                self.download()
            else:
                self.contribution_status()
        except AccountError as error:
            self.reply(error.status, {"error": str(error)})
        except sqlite3.Error:
            self.reply(503, {"error": "BudgieAI is temporarily unavailable."})

    def email_form(self, purpose: str, token: str, problem: str = "") -> None:
        if problem and not TOKEN.fullmatch(token):
            self.html_page(400, "Invalid email link", "<p>Request a new link in the Android app.</p>")
            return
        title, label, autocomplete = (
            ("Verify your email", "Your current password", "current-password") if purpose == "verify"
            else ("Reset your password", "New password", "new-password")
        )
        self.html_page(400 if problem else 200, title, f"""
            <p>{html.escape(problem)}</p>
            <form method="post" action="/{purpose}">
              <input type="hidden" name="token" value="{token}">
              <label>{label} <input type="password" name="password" autocomplete="{autocomplete}"
                maxlength="128" required></label>
              <button type="submit" {'' if token else 'disabled'}>Continue</button>
            </form><script>{READ_EMAIL_LINK}</script>""", email_script=True)

    def html_page(self, status: int, title: str, body: str, *, email_script: bool = False) -> None:
        document = (f'<!doctype html><html lang="en"><meta charset="utf-8">'
                    f'<meta name="viewport" content="width=device-width, initial-scale=1">'
                    f'<title>BudgieAI | {title}</title><main><h1>{title}</h1>{body}</main></html>').encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(document)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        policy = "default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
        if email_script:
            digest = base64.b64encode(hashlib.sha256(READ_EMAIL_LINK.encode()).digest()).decode()
            policy += f"; script-src 'sha256-{digest}'"
        self.send_header("Content-Security-Policy", policy)
        self.end_headers()
        self.wfile.write(document)

    def download(self) -> None:
        self.limit_ip("download", 8, 3600)
        apk = self.server.apk
        if apk is None or not apk.is_file():
            self.reply(HTTPStatus.NOT_FOUND, {"error": "Android download is not available."})
            return
        self.server.accounts.limit("download:global", 60, 3600)
        if not self.server.download_slots.acquire(blocking=False):
            raise AccountError(429, "Downloads are busy. Try again shortly.")
        try:
            self.send_apk(apk)
        finally:
            self.server.download_slots.release()

    def send_apk(self, apk):
        with apk.open("rb") as stream:
            size = fstat(stream.fileno()).st_size
            with self.server.accounts.connect() as db:
                download_id = db.execute(
                    "INSERT INTO downloads (started_at, bytes) VALUES (?, ?)", (int(time()), size),
                ).lastrowid
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.android.package-archive")
            self.send_header("Content-Disposition", 'attachment; filename="budgie-ai.apk"')
            self.send_header("Content-Length", str(size))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            shutil.copyfileobj(stream, self.wfile, length=64 * 1024)
            self.wfile.flush()
            with self.server.accounts.connect() as db:
                db.execute("UPDATE downloads SET completed_at = ? WHERE id = ?", (int(time()), download_id))
