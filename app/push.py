"""Endpoints that Pub/Sub calls. They are public, so each request must prove who sent it."""

import base64
import logging
from typing import Annotated
from uuid import UUID

import requests
from cachecontrol import CacheControl
from fastapi import APIRouter, Header, HTTPException, Request, Response
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)
router = APIRouter(prefix="/internal/pubsub", include_in_schema=False)


class PushVerifier:
    """Accept only tokens signed by Google for this audience and this service account."""

    def __init__(self, audience: str, email: str, request=None):
        self._audience = audience
        self._email = email
        # Google's signing keys are cached for as long as their response headers allow.
        self._request = request or GoogleRequest(CacheControl(requests.Session()))

    def check(self, authorization: str | None) -> None:
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(401, "Missing token.")
        try:
            claims = id_token.verify_oauth2_token(token, self._request, self._audience)
        except TransportError as error:
            raise HTTPException(503, "Could not fetch the signing keys.") from error
        except (GoogleAuthError, ValueError) as error:
            log.warning("push token rejected: %s", type(error).__name__)
            raise HTTPException(401, "Invalid token.") from error
        if claims.get("email") != self._email or claims.get("email_verified") is not True:
            raise HTTPException(403, "Wrong sender.")


class Message(BaseModel):
    data: str


class Envelope(BaseModel):
    message: Message
    # Pub/Sub counts attempts only on subscriptions with a dead-letter policy.
    attempt: int = Field(1, alias="deliveryAttempt", ge=1)

    def file_id(self) -> str:
        return str(UUID(base64.b64decode(self.message.data).decode()))


def _authorize(request: Request, authorization: str | None) -> None:
    if not request.app.state.push_verifier:
        raise HTTPException(404, "Not found.")
    request.app.state.push_verifier.check(authorization)


Authorization = Annotated[str | None, Header()]


@router.post("/deliver", status_code=204)
def deliver(request: Request, envelope: Envelope, authorization: Authorization = None):
    """A 204 acknowledges the message. Any error makes Pub/Sub try again later."""
    _authorize(request, authorization)
    file_id = envelope.file_id()
    try:
        request.app.state.pipeline.handle(file_id, envelope.attempt)
    except Exception as error:
        log.warning("file=%s attempt=%d failed: %s", file_id, envelope.attempt, error)
        raise HTTPException(500, "Not processed.") from error
    return Response(status_code=204)


@router.post("/dead-letter", status_code=204)
def dead_letter(request: Request, envelope: Envelope, authorization: Authorization = None):
    _authorize(request, authorization)
    request.app.state.pipeline.dead_letter(envelope.file_id())
    return Response(status_code=204)
