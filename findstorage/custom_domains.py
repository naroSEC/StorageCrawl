"""Discover and verify storage hosts under the requested site's domain.

The Public Suffix List prevents confusing unrelated ``*.co.kr`` sites or
different tenants of a private suffix such as ``*.github.io``.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from http.client import HTTPConnection, HTTPSConnection, HTTPException, IncompleteRead
import ipaddress
import re
import socket
from urllib.parse import urlsplit

import tldextract

from .extract import _CANDIDATE, _SCHEME_START, _normalize, _variants
from .fetch import DEFAULT_USER_AGENT


_TLD_EXTRACT = tldextract.TLDExtract(
    suffix_list_urls=(), include_psl_private_domains=True
)
_PROTOCOL_START = re.compile(r"(?<!:)//")
_S3_XML = re.compile(r"<(?:(?:[A-Za-z][\w-]*):)?(?:Error|ListBucketResult)\b", re.I)
_ASSET_EXTENSIONS = {
    ".avif", ".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp",
    ".pdf", ".mp3", ".mp4", ".webm", ".woff", ".woff2",
}


@dataclass(frozen=True)
class ProbeResult:
    provider: str | None
    evidence: tuple[str, ...] = ()
    checked_url: str | None = None
    error: str | None = None


class _PinnedHTTPConnection(HTTPConnection):
    def __init__(self, host: str, pinned_ip: str, **kwargs):
        super().__init__(host, **kwargs)
        self._pinned_ip = pinned_ip

    def connect(self):
        self.sock = socket.create_connection(
            (self._pinned_ip, self.port), self.timeout, self.source_address
        )


class _PinnedHTTPSConnection(HTTPSConnection):
    def __init__(self, host: str, pinned_ip: str, **kwargs):
        super().__init__(host, **kwargs)
        self._pinned_ip = pinned_ip

    def connect(self):
        self.sock = socket.create_connection(
            (self._pinned_ip, self.port), self.timeout, self.source_address
        )
        # Connect to the validated IP while retaining the original hostname
        # for TLS SNI and certificate verification.
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)


@lru_cache(maxsize=4096)
def registrable_domain(host: str) -> str | None:
    """Return the eTLD+1 using the bundled, offline Public Suffix List."""
    host = host.lower().rstrip(".")
    try:
        ipaddress.ip_address(host)
        return None
    except ValueError:
        pass
    result = _TLD_EXTRACT(host)
    if not result.domain or not result.suffix:
        # No known public suffix: fail closed rather than group unrelated
        # hosts under a guessed root domain.
        return None
    return f"{result.domain}.{result.suffix}"


def extract_same_site_urls(source: str, page_url: str, site_url: str) -> list[str]:
    """Extract absolute URLs on sibling subdomains of the requested site.

    Only URLs present in this document are considered. Query and fragment are
    removed by the shared normalizer so signed tokens are not emitted.
    """
    site_host = urlsplit(site_url).hostname
    page_host = urlsplit(page_url).hostname
    if not site_host:
        return []
    root = registrable_domain(site_host)
    if root is None:
        return []

    found: dict[str, None] = {}
    for variant in _variants(source):
        starts = {hit.start() for hit in _SCHEME_START.finditer(variant)}
        starts.update(hit.start() for hit in _PROTOCOL_START.finditer(variant))
        for start in sorted(starts):
            hit = _CANDIDATE.match(variant, start)
            if hit is None:
                continue
            if re.match(r"(?i)%2f", variant[hit.end():]):
                continue
            parsed = _normalize(hit.group(), page_url)
            if parsed is None:
                continue
            normalized, host, _ = parsed
            if host in (site_host.lower(), (page_host or "").lower()):
                continue
            if registrable_domain(host) == root:
                found[normalized] = None
    return list(found)


def _resolve_address(host: str, port: int, require_public: bool) -> tuple[str | None, str | None]:
    try:
        records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        return None, f"DNS lookup failed: {exc}"
    addresses = list(dict.fromkeys(record[4][0] for record in records))
    if not addresses:
        return None, "DNS lookup returned no addresses"
    if require_public and any(not ipaddress.ip_address(ip).is_global for ip in addresses):
        return None, "blocked: candidate host resolves to a non-public IP address"
    # Prefer IPv4 when both families exist; the chosen address is pinned for
    # both requests, avoiding a second DNS lookup between validation and use.
    addresses.sort(key=lambda ip: ipaddress.ip_address(ip).version != 4)
    return addresses[0], None


def _request_once(
    url: str, *, method: str, timeout: float, max_bytes: int, pinned_ip: str
):
    parsed = urlsplit(url)
    host = parsed.hostname
    if host is None:
        return None, {}, "", "invalid probe URL"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    connection_type = _PinnedHTTPSConnection if parsed.scheme == "https" else _PinnedHTTPConnection
    connection = connection_type(host, pinned_ip, port=port, timeout=timeout)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    try:
        connection.request(
            method,
            path,
            headers={
                "User-Agent": DEFAULT_USER_AGENT,
                "Accept": "*/*",
                "Accept-Encoding": "identity",
            },
        )
        response = connection.getresponse()
        status = response.status
        headers = {key.lower(): value for key, value in response.getheaders()}
        if method == "HEAD":
            body = ""
        else:
            try:
                raw = response.read(max_bytes)
            except IncompleteRead as exc:
                raw = exc.partial
            body = raw.decode("utf-8", errors="replace")
        return status, headers, body, None
    except (OSError, HTTPException) as exc:
        return None, {}, "", str(exc)
    finally:
        connection.close()


def _classify_response(headers: dict[str, str], body: str) -> tuple[str | None, tuple[str, ...]]:
    server = headers.get("server", "").lower()
    xml_storage = bool(_S3_XML.search(body))

    if "amazons3" in server:
        return "AWS S3", ("Server: AmazonS3",)

    if "windows-azure-blob" in server or "x-ms-blob-type" in headers:
        return "Azure Storage", ("Azure Blob response header",)
    if "x-ms-request-id" in headers and "x-ms-version" in headers and xml_storage:
        return "Azure Storage", ("x-ms-request-id + x-ms-version + XML",)

    if "aliyunoss" in server or "x-oss-request-id" in headers:
        return "Alibaba Cloud OSS", ("Aliyun OSS response header",)
    if "x-goog-generation" in headers or "x-goog-storage-class" in headers:
        return "Google Cloud Storage", ("Google Cloud Storage object header",)
    if "x-bz-file-id" in headers or "x-bz-content-sha1" in headers:
        return "Backblaze B2", ("Backblaze B2 object header",)
    if "x-obs-request-id" in headers:
        return "Huawei Cloud OBS", ("x-obs-request-id",)
    if "x-cos-request-id" in headers:
        return "Tencent Cloud COS", ("x-cos-request-id",)
    if "wasabis3" in server:
        return "Wasabi", ("Server: WasabiS3",)
    if "minio" in server or "x-minio-deployment-id" in headers:
        return "MinIO", ("MinIO response header",)
    if "x-rgw-object-type" in headers:
        return "Ceph RGW", ("x-rgw-object-type",)
    if "x-amz-bucket-region" in headers and (
        xml_storage or "x-amz-request-id" in headers or "x-amz-id-2" in headers
    ):
        return "AWS S3", ("x-amz-bucket-region + S3 response",)
    if "x-amz-request-id" in headers and "x-amz-id-2" in headers:
        # Several S3-compatible services copy these AWS response headers.
        return "S3-compatible object storage", ("x-amz-request-id + x-amz-id-2",)
    if "x-amz-request-id" in headers and xml_storage:
        return "S3-compatible object storage", ("x-amz-request-id + S3 XML",)
    if "x-amz-server-side-encryption" in headers and "etag" in headers:
        return "S3-compatible object storage", ("x-amz-server-side-encryption + ETag",)

    return None, ()


def _safe_sample_url(sample_url: str | None, root_host: str) -> str | None:
    if sample_url is None:
        return None
    try:
        parsed = urlsplit(sample_url)
        root = urlsplit("https://" + root_host)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or parsed.hostname != root.hostname:
        return None
    if parsed.port != root.port or parsed.username or parsed.password:
        return None
    path = parsed.path.lower()
    if not any(path.endswith(ext) for ext in _ASSET_EXTENSIONS):
        return None
    # The URL has already been normalized by extract_same_site_urls; this is
    # a second guard against accidentally sending signed query parameters.
    return parsed._replace(query="", fragment="").geturl()


def probe_storage_host(
    host: str,
    *,
    scheme: str = "https",
    timeout: float = 5.0,
    max_bytes: int = 64 * 1024,
    sample_url: str | None = None,
    require_public: bool = False,
) -> ProbeResult:
    """GET only a candidate host's root, then optionally HEAD one shown asset.

    HTTP redirects are never followed during probing. A sample request is
    limited to a media URL already present in the main page and sends no body.
    """
    if scheme not in ("http", "https") or timeout <= 0 or max_bytes <= 0:
        raise ValueError("invalid probe options")
    try:
        parsed = urlsplit(f"{scheme}://{host}/")
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"invalid probe host: {host!r}") from exc
    if not parsed.hostname or parsed.username or parsed.password or parsed.path != "/":
        raise ValueError(f"invalid probe host: {host!r}")
    root_url = parsed.geturl()

    pinned_ip, resolve_error = _resolve_address(
        parsed.hostname, parsed.port or (443 if scheme == "https" else 80), require_public
    )
    if pinned_ip is None:
        return ProbeResult(None, (), root_url, resolve_error)

    _, headers, body, error = _request_once(
        root_url, method="GET", timeout=timeout, max_bytes=max_bytes, pinned_ip=pinned_ip
    )
    provider, evidence = _classify_response(headers, body)
    if provider:
        return ProbeResult(provider, evidence, root_url)

    safe_sample = _safe_sample_url(sample_url, parsed.netloc)
    if safe_sample is not None:
        _, headers, body, sample_error = _request_once(
            safe_sample, method="HEAD", timeout=timeout, max_bytes=max_bytes,
            pinned_ip=pinned_ip,
        )
        provider, evidence = _classify_response(headers, body)
        if provider:
            return ProbeResult(provider, evidence, safe_sample)
        error = error or sample_error
    return ProbeResult(None, (), root_url, error)
