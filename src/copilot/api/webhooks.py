"""Webhooks: tell other systems when something important happens.

When a scenario is committed to the baseline, the API sends an HTTP POST to
every registered URL. The body is signed with a secret that only the sender and
the receiver know, so the receiver can check the message really came from us.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import socket
import time
from typing import Any, Callable
from urllib.parse import urlparse

import httpx

from copilot.api.repository import WebhookRecord

SIGNATURE_HEADER = "X-Copilot-Signature"
EVENT_HEADER = "X-Copilot-Event"


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify_signature(secret: str, body: bytes, header_value: str | None) -> bool:
    """What a receiver should do: recompute the signature and compare in constant time."""
    if not header_value:
        return False
    return hmac.compare_digest(sign(secret, body), header_value)


def resolve_host(host: str) -> list[str]:
    """Every address the name points to (the real lookup; tests pass a fake one)."""
    return [info[4][0] for info in socket.getaddrinfo(host, None)]


def check_webhook_target(url: str, resolver: Callable[[str], list[str]] = resolve_host, allow_private: bool = False) -> None:
    """Refuse a webhook address that would make OUR server call something it should not (server-side request forgery).

    Anyone allowed to register a webhook could otherwise point it at http://169.254.169.254/ (cloud credentials),
    http://localhost:5432/ or an internal admin page, and read the effect from the delivery log.
    Raises ValueError with the reason. Called when the webhook is registered AND just before every delivery,
    because a DNS name can be changed to point somewhere else after registration.

    Not covered: the name could be switched between this check and the connection itself (DNS rebinding).
    Closing that needs the connection to be made to the checked address; see LIMITATIONS.md.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("url must be a full http or https address")
    if parsed.username or parsed.password:
        raise ValueError("url must not contain a username or password")
    try:
        parsed.port  # noqa: B018  (raises ValueError for a bad port such as :99999 or :abc)
    except ValueError:
        raise ValueError("url has an invalid port") from None
    try:
        addresses = [parsed.hostname] if _is_ip(parsed.hostname) else resolver(parsed.hostname)
    except OSError:
        raise ValueError("the host name does not resolve") from None
    if not addresses:
        raise ValueError("the host name does not resolve")
    if allow_private:
        return
    for text in addresses:
        ip = ipaddress.ip_address(text.split("%")[0])  # drop an IPv6 zone such as fe80::1%en0
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped  # ::ffff:127.0.0.1 is just 127.0.0.1 in disguise
        if not ip.is_global:
            raise ValueError("url points at a private, loopback or reserved address; webhooks must go to a public host")


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return False
    return True


class WebhookDispatcher:
    def __init__(
        self,
        client: httpx.Client | None = None,
        attempts: int = 3,
        backoff_seconds: float = 0.5,
        timeout: float = 5.0,
    ) -> None:
        self._client = client or httpx.Client(follow_redirects=False)  # a 302 to an internal address must not be followed
        self._attempts = attempts
        self._backoff = backoff_seconds
        self._timeout = timeout

    def deliver(self, hook: WebhookRecord, event: dict[str, Any]) -> tuple[bool, str]:
        """Send one event. Retries network errors and 5xx answers, but not 4xx (those will not improve)."""
        body = json.dumps(event, separators=(",", ":"), sort_keys=True).encode()
        headers = {
            "Content-Type": "application/json",
            EVENT_HEADER: str(event.get("event", "")),
            SIGNATURE_HEADER: sign(hook.secret, body),
        }
        detail = "no attempt made"
        for attempt in range(1, self._attempts + 1):
            try:
                response = self._client.post(hook.url, content=body, headers=headers, timeout=self._timeout)
            except httpx.HTTPError as exc:
                detail = type(exc).__name__
            else:
                if 200 <= response.status_code < 300:
                    return True, f"HTTP {response.status_code}"
                detail = f"HTTP {response.status_code}"
                if response.status_code < 500:
                    return False, detail
            if attempt < self._attempts:
                time.sleep(self._backoff * attempt)
        return False, f"{detail} after {self._attempts} attempts"
