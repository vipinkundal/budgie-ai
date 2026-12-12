import hashlib
import json
from contextlib import closing
from http.client import HTTPConnection
from threading import Thread
from urllib.parse import urlencode
from uuid import uuid4

from budgie_ai import contributions


def test_account_gate_review_and_download(tmp_path, monkeypatch):
    monkeypatch.setattr(contributions.shutil, "which", lambda name: name)
    monkeypatch.setattr(contributions, "video_duration", lambda probe, path: 3.0)
    mail = []
    identifier, rejected_id = str(uuid4()), str(uuid4())
    inbox, pending = tmp_path / "approved", tmp_path / "pending"
    video = b"recording data"
    apk = tmp_path / "budgie-ai.apk"
    apk.write_bytes(b"sample downloadable bytes")
    password = "Wood perch and millet"
    credentials = {"email": "tester@example.com", "password": password}

    with contributions.ContributionServer(0, inbox, lambda *message: mail.append(message),
                                          pending=pending, apk=apk) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()

        def request(method, path, data=None, *, token=None, media_type="application/json", consent=None):
            headers = {"Content-Type": media_type}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            if consent is not None:
                headers["X-Budgie-Consent"] = consent
            if isinstance(data, dict):
                data = json.dumps(data).encode()
            with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=10)) as connection:
                connection.request(method, path, body=data, headers=headers)
                response = connection.getresponse()
                body = response.read()
                return response.status, json.loads(body) if response.headers.get_content_type() == "application/json" else body

        def submit(recording_id, session=None, consent=contributions.CONSENT_VERSION):
            return request("PUT", f"/v1/contributions/{recording_id}", video, token=session,
                           media_type="video/mp4", consent=consent)

        def blocked(session=None):
            return request("PUT", f"/v1/contributions/{identifier}", token=session,
                           media_type="video/mp4", consent=contributions.CONSENT_VERSION)[0]

        try:
            assert blocked() == 401
            assert request("POST", "/v1/signup", credentials)[0] == 202
            assert request("POST", "/v1/resend", {"email": credentials["email"]})[0] == 429
            assert mail[0][:2] == (credentials["email"], "verify")
            _, login = request("POST", "/v1/login", credentials)
            session = login["token"]
            assert login["verified"] is False
            assert blocked(session) == 403
            challenge = mail[0][2]
            assert request("GET", "/verify")[0] == 200
            assert request("GET", "/v1/account", token=session)[1] == {"verified": False}
            form = urlencode({"token": challenge, "password": password})
            assert request("POST", "/verify", form, media_type="application/x-www-form-urlencoded")[0] == 200
            assert request("POST", "/verify", form, media_type="application/x-www-form-urlencoded")[0] == 400
            assert request("GET", "/v1/account", token=session)[1] == {"verified": True}
            assert request("PUT", f"/v1/contributions/{identifier}", token=session,
                           media_type="video/mp4", consent="")[0] == 400
            assert submit(identifier, session) == (202, {"state": "pending", "contribution_id": identifier})
            assert submit(identifier, session)[0] == 202
            assert not (inbox / identifier).exists()
            with server.accounts.connect() as db:
                assert db.execute("SELECT count(*) FROM approved_uploads").fetchone()[0] == 0

            assert submit(rejected_id, session)[0] == 202
            server.review.decide(rejected_id, False)
            assert not (pending / rejected_id).exists()
            assert not (inbox / rejected_id).exists()
            assert request("GET", f"/v1/contributions/{rejected_id}", token=session)[0] == 404

            server.review.decide(identifier, True)
            assert submit(identifier, session) == (200, {"state": "approved", "contribution_id": identifier})
            assert not (pending / identifier).exists()
            assert (inbox / identifier / "original.mp4").read_bytes() == video
            assert request("GET", "/download/budgie-ai.apk") == (200, apk.read_bytes())
            with server.accounts.connect() as db:
                approved = db.execute("SELECT id, sha256 FROM approved_uploads").fetchall()
                assert [tuple(row) for row in approved] == [(identifier, hashlib.sha256(video).hexdigest())]
                assert db.execute("SELECT count(*) FROM accounts WHERE verified_at IS NOT NULL").fetchone()[0] == 1
                assert db.execute("SELECT count(*) FROM downloads WHERE completed_at IS NOT NULL").fetchone()[0] == 1
            assert request("POST", "/v1/logout", {}, token=session)[0] == 200
            assert blocked(session) == 401
        finally:
            server.shutdown()
            worker.join()
