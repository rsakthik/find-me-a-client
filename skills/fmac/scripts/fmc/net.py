"""Polite web client: says who it is, waits between requests to one host, never touches private addresses.

Adapted from LeadHound (MIT, Copyright (c) 2026 kalidatuna). See THIRD_PARTY_NOTICES.md.
"""
from __future__ import annotations

import ipaddress
import json
import os
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlparse

from . import __version__

USER_AGENT = f"find-me-a-client/{__version__}"
MAX_BYTES = 3_000_000
HOST_WAIT = {"nominatim.openstreetmap.org": 1.1,
             "overturemaps-us-west-2.s3.us-west-2.amazonaws.com": 0}  # built for many small reads at once


class FetchError(Exception):
    pass


class CertificateError(FetchError):
    pass


class TooSlow(FetchError):
    """No answer in time. That does not prove that the site is down."""


class BlockedHere(FetchError):
    """Our own network refused the address, so it says nothing about the website."""


def is_public_host(host: str) -> bool:
    """False for localhost, home networks and cloud metadata addresses. A web page must not steer us there."""
    if os.environ.get("FMC_ALLOW_PRIVATE") == "1":  # used by the tests, which run a local website
        return True
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError):
        return True  # does not resolve here: the request itself fails or goes through a proxy
    return all(ipaddress.ip_address(i[4][0].split("%")[0]).is_global for i in infos)


def same_site(a: str, b: str) -> bool:
    """shop.example.com and example.com are one site. example.com and other.com are not."""
    def root(url):
        host = (urlparse(url).hostname or "").lower().rstrip(".")
        parts = host.split(".")
        if ":" in host or parts[-1].isdigit():  # an IP address
            return host
        keep = 3 if len(parts) > 2 and len(parts[-1]) == 2 and parts[-2] in ("co", "com", "org", "net", "gov", "ac", "edu") else 2
        return ".".join(parts[-keep:])
    return root(a) == root(b)


def check_url(url: str) -> None:
    u = urlparse(url)
    if u.scheme.lower() not in ("http", "https") or not u.hostname:
        raise FetchError(f"{url[:80]}: only http and https addresses can be opened")
    if not is_public_host(u.hostname):
        raise FetchError(f"{u.hostname}: private network address refused")


class _Away(Exception):
    pass


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Never follows a site to a different site. Hacked pages send people to places we do not want to open."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not same_site(req.full_url, newurl):
            raise _Away(newurl)
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_Redirects())


@dataclass
class Response:
    status: int
    url: str
    headers: dict
    body: bytes
    moved_to: str = ""  # a different site this address wanted to send us to. Not opened

    def text(self) -> str:
        ctype = self.headers.get("content-type", "")
        enc = ctype.split("charset=")[-1].split(";")[0].strip(' "') if "charset=" in ctype else "utf-8"
        try:
            return self.body.decode(enc or "utf-8", errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.body.decode("utf-8", errors="replace"))


class Fetcher:
    def __init__(self, wait: float = 0.3, timeout: float = 15):
        self.wait, self.timeout = wait, timeout
        self._next: dict[str, float] = {}
        self._lock = threading.Lock()

    def _pause(self, host: str) -> None:
        with self._lock:
            now = time.monotonic()
            at = max(now, self._next.get(host, 0))
            self._next[host] = at + HOST_WAIT.get(host, self.wait)
        time.sleep(at - now)

    def request(self, url: str, method: str = "GET", data: bytes | None = None, headers: dict | None = None,
                timeout: float | None = None, most: int = MAX_BYTES) -> Response:
        check_url(url)
        self._pause(urlparse(url).netloc)
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"User-Agent": USER_AGENT, **(headers or {})})
        try:
            with _opener.open(req, timeout=timeout or self.timeout) as r:
                return Response(r.status, r.geturl(), {k.lower(): v for k, v in r.headers.items()}, r.read(most))
        except _Away as e:
            return Response(302, url, {}, b"", moved_to=str(e))
        except urllib.error.HTTPError as e:
            return Response(e.code, e.geturl() or url, {k.lower(): v for k, v in (e.headers or {}).items()}, b"")
        except (OSError, ValueError, urllib.error.URLError) as e:
            reason = getattr(e, "reason", e)
            if isinstance(reason, TimeoutError):
                raise TooSlow(f"{url[:120]}: no answer in time") from e
            kind = (CertificateError if isinstance(reason, ssl.SSLCertVerificationError)
                    else BlockedHere if "Tunnel connection failed" in str(reason) else FetchError)
            raise kind(f"{url[:120]}: {reason}") from e
