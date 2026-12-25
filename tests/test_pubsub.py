"""The Pub/Sub path, with a local stand-in that signs, retries and dead-letters like Pub/Sub."""

import base64
import datetime
import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from google.auth import crypt, jwt

from app.broker import MAX_ATTEMPTS, PubSubBroker
from app.push import PushVerifier

AUDIENCE = "test-audience"
SENDER = "push@example.iam.gserviceaccount.com"
DELIVER = "/internal/pubsub/deliver"
DEAD_LETTER = "/internal/pubsub/dead-letter"


def make_signer():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    public = certificate.public_bytes(serialization.Encoding.PEM).decode()
    return crypt.RSASigner.from_string(private, key_id="test-key"), public


SIGNER, CERTIFICATE = make_signer()
STRANGER, _ = make_signer()


def google_keys(url, method="GET", **_):
    return SimpleNamespace(status=200, data=json.dumps({"test-key": CERTIFICATE}).encode())


def token(signer=SIGNER, **changes):
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com",
        "aud": AUDIENCE,
        "email": SENDER,
        "email_verified": True,
        "iat": now,
        "exp": now + 300,
    }
    return jwt.encode(signer, claims | changes).decode()


def envelope(file_id, attempt=None):
    body = {"message": {"data": base64.b64encode(file_id.encode()).decode(), "messageId": "1"}}
    return body | ({"deliveryAttempt": attempt} if attempt else {})


class FakePubSub:
    """Takes publish calls and pushes each message until it is acknowledged or set aside."""

    def __init__(self, client):
        self.client = client
        self.pool = ThreadPoolExecutor(max_workers=4)
        self.closed = threading.Event()

    def post(self, url, json, timeout):
        assert url == "https://pubsub.googleapis.com/v1/projects/p/topics/t:publish"
        for message in json["messages"]:
            self.pool.submit(self.push, base64.b64decode(message["data"]).decode())
        response = requests.Response()
        response.status_code = 200
        return response

    def push(self, file_id):
        headers = {"Authorization": f"Bearer {token()}"}
        for attempt in range(1, MAX_ATTEMPTS + 1):
            body = envelope(file_id, attempt)
            if self.client.post(DELIVER, headers=headers, json=body).status_code == 204:
                return
            self.closed.wait(0.01)
        self.client.post(DEAD_LETTER, headers=headers, json=envelope(file_id))

    def close(self):
        self.closed.set()
        self.pool.shutdown()


@pytest.fixture
def pubsub(app_client, swap_state):
    fake = FakePubSub(app_client)
    verifier = PushVerifier(AUDIENCE, SENDER, request=google_keys)
    swap_state("broker", PubSubBroker("projects/p/topics/t", session=fake))
    swap_state("push_verifier", verifier)
    yield fake
    fake.close()


def push(client, path=DELIVER, bearer=None, body=None):
    headers = {"Authorization": f"Bearer {bearer}"} if bearer else {}
    return client.post(path, headers=headers, json=body or envelope(str(uuid.uuid4())))


def kinds(file):
    return [event["kind"] for event in file["events"]]


def load(visitor, fail_times=0):
    file = visitor.wait(visitor.send("a-january", fail_times), "needs_review")
    assert visitor.approve(file).status_code == 202
    return file["id"]


def test_retries_are_logged_and_the_file_loads_once(pubsub, visitor):
    file = visitor.wait(load(visitor, fail_times=2), "loaded")
    assert kinds(file).count("attempt_failed") == 2
    assert [e["detail"][:9] for e in file["events"] if e["kind"] == "attempt_failed"] == [
        "Attempt 1",
        "Attempt 2",
    ]
    assert visitor.members() == 96


def test_dead_letter_keeps_the_last_error_and_can_be_replayed(pubsub, visitor):
    file_id = load(visitor, fail_times=MAX_ATTEMPTS)
    file = visitor.wait(file_id, "dead_letter")
    assert kinds(file).count("attempt_failed") == MAX_ATTEMPTS
    assert file["error"].startswith(f"Attempt {MAX_ATTEMPTS}: simulated failure")
    assert visitor.members() == 0

    # Pub/Sub can forward the same dead letter twice.
    again = push(visitor.client, DEAD_LETTER, token(), envelope(file_id))
    assert again.status_code == 204
    assert kinds(visitor.wait(file_id, "dead_letter")).count("dead_letter") == 1

    assert visitor.post(f"/api/files/{file_id}/replay").status_code == 202
    assert visitor.wait(file_id, "loaded")["rows_loaded"] == 96


def test_a_late_dead_letter_does_not_undo_a_load(pubsub, visitor):
    file_id = load(visitor)
    visitor.wait(file_id, "loaded")
    push(visitor.client, DEAD_LETTER, token(), envelope(file_id))
    assert visitor.wait(file_id, "loaded")["rows_loaded"] == 96


def test_a_message_for_a_deleted_file_is_acknowledged(pubsub, app_client):
    assert push(app_client, bearer=token()).status_code == 204


@pytest.mark.parametrize("path", [DELIVER, DEAD_LETTER])
@pytest.mark.parametrize(
    ("bearer", "status"),
    [
        (None, 401),
        ("not-a-token", 401),
        (token(aud="another-service"), 401),
        (token(iss="https://example.com"), 401),
        (token(iat=1, exp=2), 401),
        (token(signer=STRANGER), 401),
        (token(email="someone@example.com"), 403),
        (token(email_verified=False), 403),
    ],
    ids=["none", "malformed", "audience", "issuer", "expired", "signature", "sender", "unverified"],
)
def test_other_callers_are_rejected(pubsub, app_client, path, bearer, status):
    assert push(app_client, path, bearer).status_code == status


def test_push_endpoints_do_not_exist_without_pubsub(app_client):
    assert push(app_client, bearer=token()).status_code == 404


def test_a_failed_publish_is_reported():
    class Down:
        def post(self, *_, **__):
            response = requests.Response()
            response.status_code = 503
            return response

    with pytest.raises(requests.HTTPError):
        PubSubBroker("projects/p/topics/t", session=Down()).publish("x")
