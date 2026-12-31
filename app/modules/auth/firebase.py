"""Cryptographic Firebase ID Token verifier (RS256 via Google public X.509 certs).

Never trusts unverified client-supplied email/uid claims. Requires `FIREBASE_PROJECT_ID`
to be configured in environment variables before enabling Google/Firebase login.
"""

import time
from collections.abc import Callable
from typing import Any

import httpx
import jwt
from cryptography.x509 import load_pem_x509_certificate

from app.core.config import get_settings
from app.core.exceptions import ForbiddenError, UnauthorizedError

GOOGLE_CERTS_URL = (
    "https://www.googleapis.com/robot/v1/metadata/x509/"
    "securetoken@system.gserviceaccount.com"
)

_cert_cache: dict[str, str] = {}
_cert_cache_expires_at: float = 0.0

# Optional override hook for automated unit tests (never used in production)
_verifier_override: Callable[[str], dict[str, Any]] | None = None


def set_firebase_verifier_override(fn: Callable[[str], dict[str, Any]] | None) -> None:
    global _verifier_override
    _verifier_override = fn


async def _get_google_certs() -> dict[str, str]:
    global _cert_cache, _cert_cache_expires_at
    now = time.monotonic()
    if _cert_cache and now < _cert_cache_expires_at:
        return _cert_cache

    async with httpx.AsyncClient(timeout=8.0) as client:
        resp = await client.get(GOOGLE_CERTS_URL)
        resp.raise_for_status()
        certs = resp.json()

    cache_control = resp.headers.get("cache-control", "")
    ttl = 3600
    for part in cache_control.split(","):
        part = part.strip()
        if part.startswith("max-age="):
            try:
                ttl = max(300, int(part.split("=", 1)[1]))
            except ValueError:
                pass

    _cert_cache = certs
    _cert_cache_expires_at = now + ttl
    return certs


async def verify_firebase_id_token(id_token: str) -> dict[str, Any]:
    """Verify a Firebase ID token and return validated claims (`sub`, `email`, `name`, `picture`)."""
    if _verifier_override is not None:
        return _verifier_override(id_token)

    project_id = get_settings().firebase_project_id
    if not project_id:
        raise ForbiddenError(
            "FIREBASE_NOT_CONFIGURED",
            "Firebase login is not configured on the server (set FIREBASE_PROJECT_ID).",
        )

    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("FIREBASE_TOKEN_INVALID", "Malformed Firebase ID token.") from exc

    kid = header.get("kid")
    if not kid:
        raise UnauthorizedError("FIREBASE_TOKEN_INVALID", "Missing token key identifier (kid).")

    try:
        certs = await _get_google_certs()
    except Exception as exc:
        raise UnauthorizedError(
            "FIREBASE_CERTS_UNAVAILABLE", "Unable to fetch Google verification certificates."
        ) from exc

    pem = certs.get(kid)
    if not pem:
        raise UnauthorizedError("FIREBASE_TOKEN_INVALID", "Unknown Firebase signing key.")

    try:
        pub_key = load_pem_x509_certificate(pem.encode("utf-8")).public_key()
        claims = jwt.decode(
            id_token,
            key=pub_key,
            algorithms=["RS256"],
            audience=project_id,
            issuer=f"https://securetoken.google.com/{project_id}",
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("FIREBASE_TOKEN_EXPIRED", "Firebase ID token has expired.") from exc
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("FIREBASE_TOKEN_INVALID", "Invalid Firebase ID token.") from exc

    if not claims.get("sub") or not claims.get("email"):
        raise UnauthorizedError("FIREBASE_TOKEN_INVALID", "Token missing required email/subject claims.")
    if not claims.get("email_verified", False):
        raise ForbiddenError("EMAIL_NOT_VERIFIED", "Google/Firebase email address is not verified.")
    return claims
