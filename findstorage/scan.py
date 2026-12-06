"""Combine landing-page fetching, optional rendering, and URL extraction."""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .custom_domains import _safe_sample_url, extract_same_site_urls, probe_storage_host
from .extract import extract_storage_urls
from .fetch import PageSnapshot, fetch_chain, validate_url
from .render import HeadlessSession


@dataclass(frozen=True)
class Finding:
    provider: str
    url: str
    found_on: tuple[str, ...]
    evidence: tuple[str, ...] = ()


@dataclass
class ScanResult:
    input_url: str
    visited: list[dict] = field(default_factory=list)
    matches: list[Finding] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    truncated_pages: list[str] = field(default_factory=list)
    probes: list[dict] = field(default_factory=list)
    probe_warnings: list[str] = field(default_factory=list)


def scan_site(
    url: str,
    *,
    timeout: float = 15.0,
    max_redirects: int = 10,
    max_bytes: int = 5 * 1024 * 1024,
    renderer: HeadlessSession | None = None,
    wait_ms: int = 1500,
    custom_domains: bool = True,
    max_hosts: int = 100,
    probe_timeout: float = 5.0,
) -> ScanResult:
    url = validate_url(url)
    if max_hosts < 0 or probe_timeout <= 0:
        raise ValueError("max_hosts cannot be negative; probe_timeout must be positive")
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
    evidence_by_match: dict[tuple[str, str], tuple[str, ...]] = {}
    candidate_hosts: dict[str, dict[str, list[str]]] = {}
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

        if custom_domains:
            candidate_sources = (
                (snapshot.text, snapshot.url),
                (snapshot.redirect_to or "", url),
                (snapshot.url, url),
            )
            for source_text, base_url in candidate_sources:
                for candidate in extract_same_site_urls(source_text, base_url, url):
                    host = urlsplit(candidate).netloc
                    if not host:
                        continue
                    urls = candidate_hosts.setdefault(host, {})
                    sources = urls.setdefault(candidate, [])
                    if snapshot.url not in sources:
                        sources.append(snapshot.url)

    if custom_domains:
        if len(candidate_hosts) > max_hosts:
            result.probe_warnings.append(
                f"same-site host limit {max_hosts} reached; "
                f"{len(candidate_hosts) - max_hosts} host(s) not checked"
            )
        for host, urls in list(candidate_hosts.items())[:max_hosts]:
            ordered_urls = sorted(urls, key=lambda candidate: urlsplit(candidate).scheme != "https")
            schemes = list(dict.fromkeys(urlsplit(candidate).scheme for candidate in ordered_urls))
            confirmed = None
            for scheme in schemes:
                sample_url = next(
                    (
                        candidate for candidate in ordered_urls
                        if urlsplit(candidate).scheme == scheme
                        and _safe_sample_url(candidate, host)
                    ),
                    None,
                )
                probe = probe_storage_host(
                    host,
                    scheme=scheme,
                    timeout=probe_timeout,
                    sample_url=sample_url,
                    require_public=True,
                )
                result.probes.append({
                    "host": host,
                    "provider": probe.provider,
                    "evidence": list(probe.evidence),
                    "checked_url": probe.checked_url,
                    "error": probe.error,
                })
                if probe.error:
                    result.probe_warnings.append(f"{host}: {probe.error}")
                if probe.provider is not None:
                    confirmed = probe
                    break
            if confirmed is None:
                continue
            for candidate, sources in urls.items():
                key = (confirmed.provider, candidate)
                existing = found.setdefault(key, [])
                for source in sources:
                    if source not in existing:
                        existing.append(source)
                evidence_by_match[key] = confirmed.evidence

    result.matches = [
        Finding(provider, storage_url, tuple(sources), evidence_by_match.get((provider, storage_url), ()))
        for (provider, storage_url), sources in sorted(found.items())
    ]
    return result
