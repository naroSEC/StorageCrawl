"""Combine landing-page fetching, optional rendering, and URL extraction."""

from __future__ import annotations

from dataclasses import dataclass, field

from .extract import extract_storage_urls
from .fetch import PageSnapshot, fetch_chain, validate_url
from .render import HeadlessSession


@dataclass(frozen=True)
class Finding:
    provider: str
    url: str
    found_on: tuple[str, ...]


@dataclass
class ScanResult:
    input_url: str
    visited: list[dict] = field(default_factory=list)
    matches: list[Finding] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    truncated_pages: list[str] = field(default_factory=list)


def scan_site(
    url: str,
    *,
    timeout: float = 15.0,
    max_redirects: int = 10,
    max_bytes: int = 5 * 1024 * 1024,
    renderer: HeadlessSession | None = None,
    wait_ms: int = 1500,
) -> ScanResult:
    url = validate_url(url)
    result = ScanResult(input_url=url)
    snapshots: list[PageSnapshot] = []

    fetched = fetch_chain(url, timeout=timeout, max_redirects=max_redirects, max_bytes=max_bytes)
    snapshots.extend(fetched.snapshots)
    if fetched.error:
        result.errors.append(fetched.error)

    if renderer is not None:
        rendered = renderer.render(url, timeout=timeout, wait_ms=wait_ms, max_bytes=max_bytes)
        snapshots.extend(rendered.snapshots)
        if rendered.error:
            result.errors.append(rendered.error)

    visits: set[tuple[str, int | None]] = set()
    found: dict[tuple[str, str], list[str]] = {}
    for snapshot in snapshots:
        visit = (snapshot.url, snapshot.status)
        if visit not in visits:
            result.visited.append({"url": snapshot.url, "status": snapshot.status})
            visits.add(visit)
        if snapshot.truncated and snapshot.url not in result.truncated_pages:
            result.truncated_pages.append(snapshot.url)
        for source_text in (snapshot.text, snapshot.redirect_to or "", snapshot.url):
            for address in extract_storage_urls(source_text, snapshot.url):
                sources = found.setdefault((address.provider, address.url), [])
                if snapshot.url not in sources:
                    sources.append(snapshot.url)
    result.matches = [
        Finding(provider, storage_url, tuple(sources))
        for (provider, storage_url), sources in sorted(found.items())
    ]
    return result
