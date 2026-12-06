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


@dataclass
class _MatchAccumulator:
    provider: str
    url: str
    canonical: bool = False
    found_on: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)


def _storage_origin(url: str) -> tuple[str, str]:
    """Return a display origin and a host key, without any object path."""
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    netloc = f"[{host}]" if ":" in host else host
    port = parsed.port
    if port is not None and not (
        (parsed.scheme == "https" and port == 443)
        or (parsed.scheme == "http" and port == 80)
    ):
        netloc += f":{port}"
    return f"{parsed.scheme}://{netloc}", netloc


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
    found: dict[str, _MatchAccumulator] = {}

    def add_match(
        provider: str,
        observed_url: str,
        sources: tuple[str, ...] | list[str],
        evidence: tuple[str, ...] = (),
        *,
        confirmed_scheme: bool = False,
        canonical: bool = False,
    ) -> None:
        origin, host_key = _storage_origin(observed_url)
        entry = found.get(host_key)
        if entry is None:
            entry = _MatchAccumulator(provider, origin, canonical)
            found[host_key] = entry
        elif canonical and not entry.canonical:
            entry.provider = provider
            entry.canonical = True
            entry.evidence.clear()
        if (confirmed_scheme and not entry.canonical) or (
            origin.startswith("https://") and entry.url.startswith("http://")
        ):
            entry.url = origin
        for source in sources:
            if source not in entry.found_on:
                entry.found_on.append(source)
        if not entry.canonical or provider == entry.provider:
            for marker in evidence:
                if marker not in entry.evidence:
                    entry.evidence.append(marker)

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
                add_match(address.provider, address.url, (snapshot.url,), canonical=True)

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
                    "checked_url": _storage_origin(probe.checked_url)[0]
                    if probe.checked_url else None,
                    "error": probe.error,
                })
                if probe.error:
                    result.probe_warnings.append(f"{host}: {probe.error}")
                if probe.provider is not None:
                    confirmed = probe
                    break
            if confirmed is None:
                continue
            sources = list(dict.fromkeys(
                source for source_list in urls.values() for source in source_list
            ))
            add_match(
                confirmed.provider,
                f"{scheme}://{host}",
                sources,
                confirmed.evidence,
                confirmed_scheme=True,
            )

    result.matches = [
        Finding(entry.provider, entry.url, tuple(entry.found_on), tuple(entry.evidence))
        for entry in sorted(found.values(), key=lambda item: (item.provider, item.url))
    ]
    return result
