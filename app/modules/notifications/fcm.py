"""Firebase Cloud Messaging (FCM) HTTP v1 sender using Service Account RS256 OAuth2.

Uses zero extra dependencies beyond `PyJWT`, `cryptography`, and `httpx`.
Never hardcodes credentials; reads `FCM_CREDENTIALS_JSON_PATH` or `FCM_CREDENTIALS_JSON`
from environment variables. Falls back cleanly to `sandbox` status when unconfigured.
"""

import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import jwt

from app.core.config import get_settings

logger = logging.getLogger("aponbazar.notifications.fcm")

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"

_cached_access_token: str | None = None
_cached_token_expires_at: float = 0.0
_cached_service_account: dict[str, Any] | None = None


@dataclass
class FcmSendResult:
    status: str  # sent | sandbox | failed | unregistered
    message_id: str | None = None
    error_code: str | None = None


FcmSenderFn = Callable[[str, str, str, dict[str, str], str | None], Awaitable[FcmSendResult]]
_sender_override: FcmSenderFn | None = None


def set_fcm_sender_override(fn: FcmSenderFn | None) -> None:
    """Inject a mock sender for automated tests (never used in production)."""
    global _sender_override
    _sender_override = fn


def _load_service_account() -> dict[str, Any] | None:
    global _cached_service_account
    if _cached_service_account is not None:
        return _cached_service_account

    settings = get_settings()
    raw: str | None = None

    if settings.fcm_credentials_json:
        raw = settings.fcm_credentials_json
    elif settings.fcm_credentials_json_path:
        path = Path(settings.fcm_credentials_json_path)
        if not path.is_file():
            logger.warning("FCM_CREDENTIALS_JSON_PATH does not exist: %s", path)
            return None
        raw = path.read_text(encoding="utf-8")

    if not raw:
        return None

    try:
        creds = json.loads(raw)
        if not creds.get("client_email") or not creds.get("private_key"):
            logger.warning("FCM service account JSON missing client_email or private_key.")
            return None
        _cached_service_account = creds
        return creds
    except Exception as exc:
        logger.warning("Invalid FCM service account JSON: %s", exc)
        return None


def is_fcm_configured() -> bool:
    settings = get_settings()
    if not settings.fcm_enabled:
        return False
    creds = _load_service_account()
    return bool(creds and (creds.get("project_id") or settings.firebase_project_id))


async def _get_oauth2_access_token(creds: dict[str, Any]) -> str:
    global _cached_access_token, _cached_token_expires_at
    now = time.time()
    if _cached_access_token and now < _cached_token_expires_at - 60:
        return _cached_access_token

    assertion = jwt.encode(
        {
            "iss": creds["client_email"],
            "scope": FCM_SCOPE,
            "aud": GOOGLE_TOKEN_URL,
            "iat": int(now),
            "exp": int(now) + 3600,
        },
        creds["private_key"],
        algorithm="RS256",
    )

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            GOOGLE_TOKEN_URL,
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            },
        )
        resp.raise_for_status()
        payload = resp.json()

    _cached_access_token = payload["access_token"]
    _cached_token_expires_at = now + int(payload.get("expires_in", 3600))
    return _cached_access_token


def build_fcm_v1_payload(
    *,
    token: str,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
    link_url: str | None = None,
) -> dict[str, Any]:
    """Construct an FCM HTTP v1 message payload (all data values coerced to str)."""
    str_data: dict[str, str] = {str(k): str(v) for k, v in (data or {}).items() if v is not None}
    if link_url:
        str_data["link_url"] = link_url

    message: dict[str, Any] = {
        "token": token,
        "notification": {"title": title[:160], "body": body[:500]},
        "data": str_data,
        "android": {
            "priority": "HIGH",
            "notification": {"color": "#15B876", "sound": "default"},
        },
        "apns": {
            "payload": {"aps": {"sound": "default"}},
        },
    }
    if link_url:
        message["webpush"] = {"fcm_options": {"link": link_url}}
    return {"message": message}


async def send_fcm_message(
    *,
    token: str,
    title: str,
    body: str,
    data: dict[str, Any] | None = None,
    link_url: str | None = None,
) -> FcmSendResult:
    """Send a single push notification via FCM HTTP v1."""
    str_data = {str(k): str(v) for k, v in (data or {}).items() if v is not None}

    if _sender_override is not None:
        return await _sender_override(token, title, body, str_data, link_url)

    settings = get_settings()
    if not settings.fcm_enabled:
        return FcmSendResult(status="sandbox", error_code="FCM_DISABLED")

    creds = _load_service_account()
    project_id = (creds or {}).get("project_id") or settings.firebase_project_id
    if not creds or not project_id:
        logger.debug("FCM not configured; skipping live send (sandbox mode).")
        return FcmSendResult(status="sandbox", error_code="FCM_NOT_CONFIGURED")

    try:
        access_token = await _get_oauth2_access_token(creds)
        endpoint = f"https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"
        payload = build_fcm_v1_payload(
            token=token,
            title=title,
            body=body,
            data=str_data,
            link_url=link_url,
        )
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                endpoint,
                json=payload,
                headers={"Authorization": f"Bearer {access_token}"},
            )
    except Exception as exc:
        logger.warning("FCM HTTP v1 request failed: %s", exc)
        return FcmSendResult(status="failed", error_code="NETWORK_ERROR")

    if 200 <= resp.status_code < 300:
        msg_id = resp.json().get("name")
        return FcmSendResult(status="sent", message_id=msg_id)

    err_code = f"HTTP_{resp.status_code}"
    try:
        err_json = resp.json().get("error", {})
        details = err_json.get("details", [])
        for d in details:
            if isinstance(d, dict) and d.get("errorCode"):
                err_code = str(d["errorCode"])
                break
        if err_code == f"HTTP_{resp.status_code}" and err_json.get("status"):
            err_code = str(err_json["status"])
    except Exception:
        pass

    if err_code in ("UNREGISTERED", "SENDER_ID_MISMATCH") or resp.status_code == 404:
        return FcmSendResult(status="unregistered", error_code=err_code)

    logger.warning("FCM send failed status=%s error_code=%s", resp.status_code, err_code)
    return FcmSendResult(status="failed", error_code=err_code)
