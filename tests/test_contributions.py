import hashlib
import json
from http.client import HTTPConnection
from threading import Thread
from uuid import uuid4

from budgie_ai import contributions


def test_upload_consent_and_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(contributions.shutil, "which", lambda name: name)
    probes = []

    def probe(_, path):
        probes.append(path.read_bytes())
        return 3.0

    monkeypatch.setattr(contributions, "video_duration", probe)
    code = "a" * 32
    identifier = str(uuid4())
    inbox = tmp_path / "inbox"
    body = b"recording data"

    with contributions.ContributionServer(0, inbox, code) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()

        def submit(data, *, token=code, consent=contributions.CONSENT_VERSION):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                connection.request("PUT", f"/v1/contributions/{identifier}", data, {
                    "Content-Type": "video/mp4",
                    "Authorization": f"Bearer {token}",
                    "X-Budgie-Consent": consent,
                })
                response = connection.getresponse()
                return response.status, response.getheader("X-Budgie-Contribution-Id")
            finally:
                connection.close()

        try:
            assert submit(body, token="wrong") == (401, None)
            assert submit(body, consent="") == (400, None)
            assert list(inbox.iterdir()) == []
            assert submit(body) == (201, identifier)
            assert submit(body) == (200, identifier)
            assert submit(b"changed") == (409, None)
        finally:
            server.shutdown()
            worker.join()

    assert probes == [body]
    folder = inbox / identifier
    assert list(inbox.iterdir()) == [folder]
    assert (folder / "original.mp4").read_bytes() == body
    receipt = json.loads((folder / "receipt.json").read_text(encoding="utf-8"))
    assert receipt["sha256"] == hashlib.sha256(body).hexdigest()
    assert receipt["consent_version"] == contributions.CONSENT_VERSION
