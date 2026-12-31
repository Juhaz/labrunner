"""Opt-in HTTP diagnostics, before response projection or HTTP error handling."""

import json
import re
from collections.abc import Callable
from typing import Any

import httpx

Trace = Callable[[str], None]
_MASK = "[redacted]"
_PRIVATE = re.compile(
    r"(?:proxy-)?authorization|(?:set-)?cookie|(?:x-)?(?:consumer|api)[_-]?key|"
    r".*(?:password|token|secret)|answer|customAccessCode",
    re.IGNORECASE,
)
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _redact(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _MASK if _PRIVATE.fullmatch(k) else _redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def _body(message: httpx.Request | httpx.Response) -> str:
    if not message.content:
        return ""
    text = message.content.decode("utf-8", errors="replace")
    try:
        data = json.loads(text)
        redacted = _redact(data)
        # Keep the original text, including whitespace and unknown fields, whenever possible.
        if redacted != data:
            return json.dumps(redacted, ensure_ascii=False)
    except RecursionError:
        return "[body too deeply nested to redact]"
    except ValueError:
        request = message if isinstance(message, httpx.Request) else message.request
        if request.url.path.endswith(
            ("/accounts/login", "/accounts/refreshaccesstoken", "/submitAnswer")
        ):
            return "[redacted non-JSON body on a credential or answer endpoint]"
    return text


def format_http(message: httpx.Request | httpx.Response) -> str:
    """Format the HTTPX message without changing headers or consuming a stream."""
    if isinstance(message, httpx.Request):
        request = message
        first = f"> {request.method} {request.url}"
    else:
        request = message.request
        first = f"< {message.http_version} {message.status_code} {message.reason_phrase}"
    lines = [first]
    for name, value in message.headers.raw:
        key = name.decode("ascii", errors="replace")
        if key.lower() == "authorization" and value.lower().startswith(b"bearer "):
            shown = f"Bearer {_MASK}"
        elif key.lower() == "location" or _PRIVATE.fullmatch(key):
            shown = _MASK
        else:
            shown = value.decode("latin-1")
        lines.append(f"{key}: {shown}")
    body = _body(message)
    if body:
        lines.extend(["", body])
    text = "\n".join(lines)
    # API errors can echo the original credentials in a free-form message.
    if isinstance(message, httpx.Response) and not message.is_success:
        secrets = [
            request.headers.get("X-Consumer-Key"),
            request.headers.get("Authorization", "").removeprefix("Bearer "),
        ]
        if request.content:
            payload = json.loads(request.content)
            secrets.extend(payload.get(k) for k in ("Password", "RefreshToken", "Answer"))
        for secret in secrets:
            if secret:
                text = text.replace(secret, _MASK)
    return _CONTROLS.sub(lambda m: f"\\x{ord(m[0]):02x}", text)
