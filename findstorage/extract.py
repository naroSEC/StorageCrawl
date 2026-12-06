"""Extract provider-owned object storage URLs from page source or rendered HTML.

Only provider-owned hostnames are classified. A custom domain or a self-hosted
S3-compatible endpoint cannot be attributed reliably from HTML alone.
"""

from __future__ import annotations

from dataclasses import dataclass
import html
import re
from urllib.parse import urlsplit, urlunsplit


@dataclass(frozen=True)
class StorageAddress:
    provider: str
    url: str


_HOST = r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}"
_CANDIDATE = re.compile(
    rf"(?<![a-z0-9_.@/%\\-])(?:(?:https?:)?//)?{_HOST}(?::\d{{1,5}})?"
    r"(?:/[^\s<>\"'`\\{}|(),\[\]]*)?",
    re.IGNORECASE,
)
_SCHEME_START = re.compile(r"https?://", re.IGNORECASE)
_BARE_HOST = re.compile(rf"(?<![a-z0-9_.@/%\\-]){_HOST}", re.IGNORECASE)
_JS_ESCAPE = re.compile(r"\\(?:u00|x)([0-7][0-9a-f])", re.IGNORECASE)
_TRAILING = ".,;:!?)]}"


def _has_label(host: str, name: str) -> bool:
    return name in host.split(".")


def _is_under(host: str, suffix: str) -> bool:
    return host.endswith("." + suffix)


def classify_storage_url(host: str, path: str = "") -> str | None:
    """Return a provider for a known storage endpoint, or None.

    Rules are deliberately anchored to provider domains to reject lookalikes.
    """
    host = host.lower().rstrip(".")
    labels = host.split(".")

    if any(_is_under(host, suffix) for suffix in ("amazonaws.com", "amazonaws.com.cn")):
        if any(label == "s3" or label.startswith(("s3-", "s3express-")) for label in labels):
            return "AWS S3"
        if "s3-global" in labels or "s3express-control" in labels:
            return "AWS S3"

    if host == "storage.googleapis.com" or _is_under(host, "storage.googleapis.com"):
        return "Google Cloud Storage"
    if host in {
        "storage.cloud.google.com",
        "storage.mtls.cloud.google.com",
        "storage.mtls.googleapis.com",
        "content-storage.googleapis.com",
        "commondatastorage.googleapis.com",
    }:
        return "Google Cloud Storage"
    if host == "www.googleapis.com" and (
        path.startswith("/storage/v1/b/") or path.startswith("/download/storage/v1/b/")
    ):
        return "Google Cloud Storage"
    if re.fullmatch(r"[a-z0-9-]+-apidata\.googleusercontent\.com", host) and (
        path.startswith("/storage/v1/b/") or path.startswith("/download/storage/v1/b/")
    ):
        return "Google Cloud Storage"

    if _is_under(host, "r2.cloudflarestorage.com") or _is_under(host, "r2.dev"):
        return "Cloudflare R2"

    azure_suffixes = (
        "windows.net", "chinacloudapi.cn", "usgovcloudapi.net", "cloudapi.de"
    )
    if any(re.fullmatch(rf"[a-z0-9-]+\.(?:blob|dfs|web)\.core\.{re.escape(s)}", host)
           for s in azure_suffixes):
        return "Azure Storage"
    if re.fullmatch(r"[a-z0-9-]+\.z\d+\.(?:blob|dfs|web)\.storage\.azure\.net", host):
        return "Azure Storage"

    for suffix in ("oraclecloud.com", "oraclegovcloud.com"):
        if _is_under(host, suffix) and re.search(
            rf"(?:^|\.)(?:objectstorage|swiftobjectstorage)\.[^.]+\.{re.escape(suffix)}$",
            host,
        ):
            return "Oracle Cloud Object Storage"
    if _is_under(host, "oci.customer-oci.com") and re.search(
        r"(?:^|\.)(?:objectstorage|swiftobjectstorage)\.[^.]+\.oci\.customer-oci\.com$", host
    ):
        return "Oracle Cloud Object Storage"

    if _is_under(host, "digitaloceanspaces.com"):
        return "DigitalOcean Spaces"

    if _is_under(host, "aliyuncs.com") or _is_under(host, "aliyuncs.com.cn"):
        if any(label == "oss" or label.startswith("oss-") for label in labels):
            return "Alibaba Cloud OSS"

    if _is_under(host, "ncloudstorage.com") or _is_under(host, "ncpstorage.com"):
        return "NAVER Cloud Object Storage"

    if re.fullmatch(r"f\d+\.backblazeb2\.com", host) or re.fullmatch(
        r"(?:[a-z0-9-]+\.)?s3\.[a-z0-9-]+\.backblazeb2\.com", host
    ):
        return "Backblaze B2"

    if _is_under(host, "cloud-object-storage.appdomain.cloud"):
        return "IBM Cloud Object Storage"
    if _is_under(host, "wasabisys.com"):
        return "Wasabi"
    if _is_under(host, "linodeobjects.com"):
        return "Akamai/Linode Object Storage"
    if _is_under(host, "vultrobjects.com"):
        return "Vultr Object Storage"
    if _is_under(host, "your-objectstorage.com"):
        return "Hetzner Object Storage"

    if _is_under(host, "scw.cloud") and _has_label(host, "s3"):
        return "Scaleway Object Storage"

    if _is_under(host, "io.cloud.ovh.net") and _has_label(host, "s3"):
        return "OVHcloud Object Storage"
    if _is_under(host, "perf.cloud.ovh.net") and _has_label(host, "s3"):
        return "OVHcloud Object Storage"
    if _is_under(host, "cloud.ovh.net") and _has_label(host, "s3"):
        return "OVHcloud Object Storage"
    if _is_under(host, "cloud.ovh.net") and labels[0] == "storage":
        return "OVHcloud Object Storage"

    if _is_under(host, "myqcloud.com") or _is_under(host, "tencentcos.cn"):
        if any(label == "cos" or label.startswith("cos-") for label in labels):
            return "Tencent Cloud COS"

    if _is_under(host, "myhuaweicloud.com"):
        if any(label == "obs" or label.startswith("obs-") for label in labels):
            return "Huawei Cloud OBS"

    if _is_under(host, "bcebos.com"):
        return "Baidu Cloud BOS"

    if host == "storage.yandexcloud.net" or _is_under(host, "storage.yandexcloud.net"):
        return "Yandex Object Storage"

    if _is_under(host, "ionoscloud.com") and any(
        label == "s3" or label.startswith("s3-") for label in labels
    ):
        return "IONOS Object Storage"
    if _is_under(host, "profitbricks.com") and any(label.startswith("s3-website") for label in labels):
        return "IONOS Object Storage"

    if _is_under(host, "exo.io") and any(label.startswith("sos-") for label in labels):
        return "Exoscale Object Storage"
    if _is_under(host, "exoscale-cdn.com") and any(label.startswith("sos-") for label in labels):
        return "Exoscale Object Storage"

    if _is_under(host, "upcloudobjects.com"):
        return "UpCloud Object Storage"

    if any(_is_under(host, suffix) for suffix in (
        "t3.tigrisfiles.io", "t3.tigrisbucket.io", "t3.tigrisblob.io",
        "t3.storage.dev", "fly.storage.tigris.dev",
    )) or host in {"t3.storage.dev", "fly.storage.tigris.dev"}:
        return "Tigris Object Storage"

    if host == "storage.bunnycdn.com" or _is_under(host, "storage.bunnycdn.com"):
        return "Bunny Storage"

    if _is_under(host, "dream.io") and any(
        label == "s3" or label.startswith("objects-") for label in labels
    ):
        return "DreamObjects"

    if _is_under(host, "idrivee2.com") and _has_label(host, "s3"):
        return "IDrive e2"
    if re.search(r"\.idrivee2-\d+\.com$", host):
        return "IDrive e2"

    if _is_under(host, "volces.com") and any(label.startswith("tos-") for label in labels):
        return "Volcengine TOS"

    if _is_under(host, "ksyuncs.com") and any(label.startswith("ks3-") for label in labels):
        return "Kingsoft KS3"
    if _is_under(host, "kss.ksyun.com") or host == "kss.ksyun.com":
        return "Kingsoft KS3"

    if _is_under(host, "qiniucs.com") and _has_label(host, "s3"):
        return "Qiniu Kodo"

    if _is_under(host, "qsstor.com") and labels[0] not in {"www", "docs"}:
        return "QingStor"

    if _is_under(host, "ctyunapi.cn") and any(label.startswith("oos-") for label in labels):
        return "Tianyi Cloud OOS"

    if _is_under(host, "kakaocloud.com") and labels[0] == "objectstorage":
        return "KakaoCloud Object Storage"
    if _is_under(host, "nhncloudservice.com") and re.fullmatch(
        r"[a-z0-9-]+-api-object-storage\.nhncloudservice\.com", host
    ):
        return "NHN Cloud Object Storage"

    if host == "firebasestorage.googleapis.com" and (
        path.startswith("/v0/b/") or path.startswith("/b/")
    ):
        return "Firebase Storage"
    if (
        len(labels) == 3
        and labels[1:] == ["supabase", "co"]
        and labels[0] not in {"www", "docs", "app", "api", "status", "support"}
        and path.startswith("/storage/v1/object/")
    ):
        return "Supabase Storage"

    if host == "link.storjshare.io" or host == "gateway.storjshare.io" or _is_under(host, "gateway.storjshare.io"):
        return "Storj"

    return None


def _variants(source: str) -> list[str]:
    plain = html.unescape(source)
    decoded = _JS_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), plain).replace(r"\/", "/")
    variants = [plain]
    if decoded != plain:
        variants.append(decoded)
    # Decode URL structure only. Unquoting the whole page would turn an object
    # key such as "file%20name" into a space-terminated, truncated match.
    percent_decoded = re.sub(
        r"(?i)\b(https?)%3a%2f%2f", lambda m: m.group(1) + "://", decoded
    )
    percent_decoded = re.sub(
        r"(?i)https?://(?:[a-z0-9.-]|%2e)+(?::\d{1,5})?",
        lambda m: re.sub(r"(?i)%2e", ".", m.group()),
        percent_decoded,
    )
    percent_decoded = re.sub(
        r"(?i)(https?://[a-z0-9.-]+(?::\d{1,5})?)%2f",
        lambda m: m.group(1) + "/",
        percent_decoded,
    )
    if percent_decoded != decoded:
        variants.append(percent_decoded)
    return variants


def _normalize(candidate: str, base_url: str) -> tuple[str, str, str] | None:
    candidate = candidate.rstrip(_TRAILING)
    if candidate.startswith("//"):
        scheme = urlsplit(base_url).scheme or "https"
        candidate = scheme + ":" + candidate
    elif not re.match(r"https?://", candidate, re.IGNORECASE):
        scheme = urlsplit(base_url).scheme or "https"
        candidate = scheme + "://" + candidate
    try:
        parsed = urlsplit(candidate)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    if not host or parsed.scheme.lower() not in ("http", "https"):
        return None
    host = host.lower().rstrip(".")
    netloc = host + (f":{port}" if port is not None else "")
    # Query strings often contain short-lived signed URL credentials. The
    # storage address is the host and object path, without query or fragment.
    # A completely percent-encoded URL may encode the query delimiter too.
    # Drop it to avoid emitting signed URL credentials.
    path = re.split(r"(?i)%3f|%23", parsed.path, maxsplit=1)[0]
    normalized = urlunsplit((parsed.scheme.lower(), netloc, path or "/", "", ""))
    return normalized, host, path


def extract_storage_urls(source: str, base_url: str = "") -> list[StorageAddress]:
    """Find known cloud storage addresses in one page source string.

    Supports absolute, protocol-relative, and bare provider hostnames plus
    common HTML, JavaScript, and percent URL escaping. Output omits query and
    fragment to avoid exposing signed URL tokens.
    """
    found: dict[tuple[str, str], StorageAddress] = {}
    for variant in _variants(source):
        # finditer alone misses URLs embedded in another URL's query or in
        # adjacent CSS url() expressions because its matches do not overlap.
        # Scan scheme and bare-host starts independently as well.
        starts = {hit.start() for hit in _CANDIDATE.finditer(variant)}
        starts.update(hit.start() for hit in _SCHEME_START.finditer(variant))
        starts.update(hit.start() for hit in _BARE_HOST.finditer(variant))
        for start in sorted(starts):
            hit = _CANDIDATE.match(variant, start)
            if hit is None:
                continue
            if re.match(r"(?i)%2f", variant[hit.end():]):
                # This variant has an encoded path separator; a later variant
                # will decode that separator without altering the object key.
                continue
            parsed = _normalize(hit.group(), base_url)
            if parsed is None:
                continue
            normalized, host, path = parsed
            provider = classify_storage_url(host, path)
            if provider:
                found[(provider, normalized)] = StorageAddress(provider, normalized)
    return list(found.values())
