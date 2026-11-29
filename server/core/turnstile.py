from __future__ import annotations

import ipaddress
import json
import logging
import requests
from django.conf import settings

from core.middleware import get_client_ip

logger = logging.getLogger(__name__)

TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TURNSTILE_TIMEOUT_SECONDS = 5
TURNSTILE_MAX_TOKEN_LENGTH = 2048
TURNSTILE_ERROR_MESSAGE = "Xác thực bảo mật thất bại hoặc đã hết hạn. Vui lòng thử lại."

_NON_ROUTABLE_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fc00::/7"),
)


def _is_valid_turnstile_remote_ip(ip_str: str) -> bool:
    """Return True if ip_str is a syntactically valid, publicly routable IP address."""
    if not isinstance(ip_str, str):
        return False
    clean_ip = ip_str.strip()
    if not clean_ip:
        return False
    try:
        addr = ipaddress.ip_address(clean_ip)
    except ValueError:
        return False

    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped

    if (
        addr.is_loopback
        or addr.is_link_local
        or addr.is_unspecified
        or addr.is_multicast
    ):
        return False

    for net in _NON_ROUTABLE_NETWORKS:
        if addr.version == net.version and addr in net:
            return False

    return True


def get_turnstile_remote_ip(request) -> str | None:
    """Resolve client IP via trusted-proxy-aware middleware helper, omitting non-routable IPs."""
    if request is None:
        return None
    ip = get_client_ip(request)
    clean_ip = (ip or "").strip()
    if not _is_valid_turnstile_remote_ip(clean_ip):
        return None
    return clean_ip


def verify_turnstile_token(token: str, remote_ip: str | None = None) -> tuple[bool, str]:
    """
    Verify a Cloudflare Turnstile token against Cloudflare's siteverify API.

    Returns:
        (True, "") on success or when Turnstile is disabled.
        (False, TURNSTILE_ERROR_MESSAGE) on any validation, configuration (prod),
        network, timeout, JSON, verification, or hostname failure.
    """
    enabled = bool(getattr(settings, "TURNSTILE_ENABLED", True))
    if not enabled:
        return True, ""

    secret_key = (getattr(settings, "TURNSTILE_SECRET_KEY", "") or "").strip()
    debug = bool(getattr(settings, "DEBUG", False))

    if not secret_key:
        if not debug:
            logger.critical(
                "Turnstile enabled in production without TURNSTILE_SECRET_KEY configured"
            )
            return False, TURNSTILE_ERROR_MESSAGE
        logger.warning(
            "Turnstile enabled in DEBUG mode without TURNSTILE_SECRET_KEY; skipping verification."
        )
        return True, ""

    valid_remote_ip: str | None = None
    if isinstance(remote_ip, str):
        clean_ip = remote_ip.strip()
        if _is_valid_turnstile_remote_ip(clean_ip):
            valid_remote_ip = clean_ip

    payload: dict[str, str] = {}
    if valid_remote_ip:
        payload["remoteip"] = valid_remote_ip

    if not isinstance(token, str):
        logger.warning(
            "Turnstile verification failed: invalid token format/length (type=%s, len=%s, remoteip=%s)",
            type(token).__name__,
            0,
            payload.get("remoteip"),
        )
        return False, TURNSTILE_ERROR_MESSAGE

    clean_token = token.strip()
    if not clean_token or len(clean_token) > TURNSTILE_MAX_TOKEN_LENGTH:
        logger.warning(
            "Turnstile verification failed: invalid token format/length (type=%s, len=%s, remoteip=%s)",
            type(token).__name__,
            len(clean_token),
            payload.get("remoteip"),
        )
        return False, TURNSTILE_ERROR_MESSAGE

    payload["secret"] = secret_key
    payload["response"] = clean_token

    try:
        response = requests.post(
            TURNSTILE_VERIFY_URL,
            data=payload,
            timeout=TURNSTILE_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        data = response.json()
    except requests.Timeout:
        logger.warning(
            "Turnstile verification timed out after %ss (remoteip_sent=%s)",
            TURNSTILE_TIMEOUT_SECONDS,
            payload.get("remoteip"),
        )
        return False, TURNSTILE_ERROR_MESSAGE
    except requests.RequestException as exc:
        resp_obj = getattr(exc, "response", None)
        status_code = getattr(resp_obj, "status_code", None)
        sanitized_err = str(exc)
        if secret_key:
            sanitized_err = sanitized_err.replace(secret_key, "[REDACTED]")
        if clean_token:
            sanitized_err = sanitized_err.replace(clean_token, "[REDACTED]")
        logger.warning(
            "Turnstile verification request error: exc=%s status_code=%s remoteip_sent=%s error=%s",
            exc.__class__.__name__,
            status_code,
            payload.get("remoteip"),
            sanitized_err[:300],
        )
        return False, TURNSTILE_ERROR_MESSAGE
    except ValueError:
        status_code = getattr(response, "status_code", None)
        body_text = getattr(response, "text", None)
        snippet_len = len(body_text) if isinstance(body_text, str) else 0
        logger.warning(
            "Turnstile verification returned invalid JSON response (status_code=%s, snippet_len=%s, remoteip_sent=%s)",
            status_code,
            snippet_len,
            payload.get("remoteip"),
        )
        return False, TURNSTILE_ERROR_MESSAGE

    if not isinstance(data, dict) or data.get("success") is not True:
        if isinstance(data, dict):
            error_codes = data.get("error-codes")
            hostname = data.get("hostname")
            action = data.get("action")
            challenge_ts = data.get("challenge_ts")
            messages = data.get("messages")
            safe_raw = {k: v for k, v in data.items() if k not in ("secret", "response")}
            try:
                raw_json = json.dumps(safe_raw, ensure_ascii=False, default=str)
            except Exception:
                raw_json = "{}"
            if secret_key:
                raw_json = raw_json.replace(secret_key, "[REDACTED]")
            if clean_token:
                raw_json = raw_json.replace(clean_token, "[REDACTED]")
        else:
            error_codes = None
            hostname = None
            action = None
            challenge_ts = None
            messages = None
            raw_json = json.dumps({"non_dict_type": type(data).__name__})

        logger.warning(
            "Turnstile verification rejected: error_codes=%s hostname=%s action=%s challenge_ts=%s messages=%s remoteip_sent=%s raw_response=%s",
            error_codes,
            hostname,
            action,
            challenge_ts,
            messages,
            payload.get("remoteip"),
            raw_json,
        )
        return False, TURNSTILE_ERROR_MESSAGE

    raw_allowed = getattr(settings, "TURNSTILE_ALLOWED_HOSTNAMES", None) or []
    allowed_hostnames = [str(h).strip().lower() for h in raw_allowed if str(h).strip()]
    if not debug and allowed_hostnames:
        raw_hostname = data.get("hostname")
        hostname = raw_hostname.strip().lower() if isinstance(raw_hostname, str) else ""
        if hostname not in allowed_hostnames:
            logger.warning(
                "Turnstile verification hostname mismatch: hostname=%s allowed_hostnames=%s",
                hostname,
                allowed_hostnames,
            )
            return False, TURNSTILE_ERROR_MESSAGE

    return True, ""
