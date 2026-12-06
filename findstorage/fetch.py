"""Fetch only the requested document and its HTTP redirect chain."""

from __future__ import annotations

from dataclasses import dataclass, field
from http.client import IncompleteRead
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urldefrag, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zlib


DEFAULT_USER_AGENT = "FindStorage/0.1"


@dataclass(frozen=True)
class PageSnapshot:
    url: str
    status: int | None
    text: str
    truncated: bool = False
    redirect_to: str | None = None


@dataclass
class FetchResult:
    snapshots: list[PageSnapshot] = field(default_factory=list)
    error: str | None = None


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_OPENER = build_opener(_NoRedirect())


def validate_url(url: str) -> str:
    """Allow HTTP(S) landing-page URLs only, stripping fragments."""
    try:
        parsed = urlsplit(url)
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"invalid URL: {url!r}") from exc
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"expected an http:// or https:// URL: {url!r}")
    if re.search(r"\s", url):
        raise ValueError(f"URL contains whitespace: {url!r}")
    return urldefrag(url).url


def _decode_body(response, max_bytes: int) -> tuple[str, bool]:
    try:
        raw = response.read(max_bytes + 1)
    except IncompleteRead as exc:
        raw = exc.partial
    truncated = len(raw) > max_bytes
    raw = raw[:max_bytes]
    encoding = response.headers.get("Content-Encoding", "").lower().strip()
    if encoding in ("gzip", "x-gzip", "deflate"):
        try:
            if encoding == "deflate":
                try:
                    decoder = zlib.decompressobj()
                    expanded = decoder.decompress(raw, max_bytes + 1)
                except zlib.error:
                    decoder = zlib.decompressobj(-zlib.MAX_WBITS)
                    expanded = decoder.decompress(raw, max_bytes + 1)
            else:
                decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
                expanded = decoder.decompress(raw, max_bytes + 1)
            truncated = truncated or len(expanded) > max_bytes or not decoder.eof
            raw = expanded[:max_bytes]
        except zlib.error:
            return "", truncated
    charset = response.headers.get_content_charset() or "utf-8"
    try:
        return raw.decode(charset, errors="replace"), truncated
    except LookupError:
        return raw.decode("utf-8", errors="replace"), truncated


def fetch_chain(
    url: str,
    *,
    timeout: float = 15.0,
    max_redirects: int = 10,
    max_bytes: int = 5 * 1024 * 1024,
) -> FetchResult:
    """Read each HTTP response body, including redirect responses.

    This function never parses links or loads script, image, or CSS resources.
    """
    current = validate_url(url)
    if timeout <= 0 or max_redirects < 0 or max_bytes <= 0:
        raise ValueError("timeout and max_bytes must be positive; max_redirects cannot be negative")
    result = FetchResult()
    seen: set[str] = set()
    redirects = 0

    while True:
        if current in seen:
            result.error = f"redirect loop at {current}"
            return result
        seen.add(current)
        request = Request(
            current,
            headers={
                "User-Agent": DEFAULT_USER_AGENT,
                "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
                "Accept-Encoding": "identity",
            },
        )
        try:
            response = _OPENER.open(request, timeout=timeout)
        except HTTPError as exc:
            # Disabling automatic redirects makes urllib surface 3xx as
            # HTTPError. It still exposes headers and the response body.
            response = exc
        except (URLError, OSError, TimeoutError) as exc:
            result.error = f"{current}: {exc}"
            return result

        with response:
            status = response.status or response.code
            final_url = response.geturl()
            text, truncated = _decode_body(response, max_bytes)
            location = response.headers.get("Location")
            redirect_to = None
            if status in _REDIRECT_STATUSES and location:
                try:
                    redirect_to = urljoin(final_url, location)
                except ValueError:
                    redirect_to = location
            result.snapshots.append(PageSnapshot(final_url, status, text, truncated, redirect_to))

        if status in _REDIRECT_STATUSES and location:
            if redirects >= max_redirects:
                result.error = f"too many redirects (limit {max_redirects})"
                return result
            try:
                current = validate_url(redirect_to)
            except ValueError as exc:
                result.error = str(exc)
                return result
            redirects += 1
            continue
        if status >= 400:
            result.error = f"HTTP {status} at {final_url}"
        return result
