"""Custom storage domains discovered from the requested site's documents."""

from __future__ import annotations

from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
from unittest.mock import patch

from findstorage.custom_domains import (
    ProbeResult,
    extract_same_site_urls,
    probe_storage_host,
    registrable_domain,
)
from findstorage.fetch import FetchResult, PageSnapshot
from findstorage.scan import scan_site


class SameSiteExtractionTests(unittest.TestCase):
    def test_co_kr_subdomains_only_and_no_main_host(self):
        source = " ".join([
            '<img src="https://public.mujikorea.co.kr/files/a.png">',
            '<img src="//static.mujikorea.co.kr/app.js">',
            '<img src="https://public.mujikorea.co.kr/files/a.png">',
            '<a href="https://mujikorea.co.kr/another-page">home</a>',
            '<a href="https://other.co.kr/file">external</a>',
            '<a href="https://public.mujikorea.co.kr.evil.test/file">lookalike</a>',
            '<a href="https://mujikorea.com/file">different root</a>',
        ])
        found = extract_same_site_urls(
            source,
            "https://mujikorea.co.kr/",
            "https://mujikorea.co.kr/",
        )
        self.assertEqual(set(found), {
            "https://public.mujikorea.co.kr/files/a.png",
            "https://static.mujikorea.co.kr/app.js",
        })
        self.assertEqual(len(found), 2)

    def test_public_suffix_boundary_for_co_uk(self):
        source = " ".join([
            "https://cdn.example.co.uk/image.png",
            "https://cdn.other.co.uk/image.png",
            "https://cdn.example.co.uk.evil.test/image.png",
        ])
        found = extract_same_site_urls(
            source,
            "https://shop.example.co.uk/",
            "https://shop.example.co.uk/",
        )
        self.assertEqual(found, ["https://cdn.example.co.uk/image.png"])

    def test_private_suffix_tenants_are_separate(self):
        self.assertEqual(registrable_domain("cdn.alice.github.io"), "alice.github.io")
        self.assertEqual(
            extract_same_site_urls(
                "https://cdn.alice.github.io/a.png "
                "https://cdn.bob.github.io/b.png",
                "https://alice.github.io/",
                "https://alice.github.io/",
            ),
            ["https://cdn.alice.github.io/a.png"],
        )


class _ProbeHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler API
        self.server.hits.append(self.path)
        if self.path == "/" and getattr(self.server, "redirect_to", None):
            self.send_response(302)
            self.send_header("Location", self.server.redirect_to)
            body = b""
        elif self.path == "/" and getattr(self.server, "generic_root", False):
            self.send_response(200)
            body = b"ordinary landing response"
        elif self.path == "/":
            self.send_response(403)
            self.send_header("x-amz-request-id", "request-123")
            self.send_header("x-amz-id-2", "extended-id-456")
            body = b'<Error><Code>AccessDenied</Code></Error><a href="/linked">linked</a>'
        else:
            self.send_response(200)
            body = b"this linked page should not be fetched"
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self):  # noqa: N802 - BaseHTTPRequestHandler API
        self.server.hits.append("HEAD " + self.path)
        self.send_response(200)
        if self.path == "/image.jpg":
            self.send_header("x-amz-server-side-encryption", "AES256")
            self.send_header("ETag", '"abc"')
        self.end_headers()

    def log_message(self, format, *args):
        pass


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _ProbeHandler)
        self.server.hits = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_probe_recognizes_storage_headers_without_following_links(self):
        result = probe_storage_host(
            f"127.0.0.1:{self.server.server_port}",
            scheme="http",
            timeout=2.0,
        )
        self.assertEqual(result.provider, "S3-compatible object storage")
        self.assertTrue(result.evidence)
        self.assertEqual(self.server.hits, ["/"])

    def test_public_only_probe_rejects_loopback_before_request(self):
        result = probe_storage_host(
            f"127.0.0.1:{self.server.server_port}",
            scheme="http",
            timeout=2.0,
            require_public=True,
        )
        self.assertIsNone(result.provider)
        self.assertTrue(result.error)
        self.assertEqual(self.server.hits, [])

    def test_probe_does_not_follow_an_external_redirect(self):
        other = ThreadingHTTPServer(("127.0.0.1", 0), _ProbeHandler)
        other.hits = []
        other_thread = threading.Thread(target=other.serve_forever, daemon=True)
        other_thread.start()
        try:
            self.server.redirect_to = f"http://localhost:{other.server_port}/external"
            result = probe_storage_host(
                f"127.0.0.1:{self.server.server_port}",
                scheme="http",
                timeout=2.0,
            )
            self.assertIsNone(result.provider)
            self.assertEqual(self.server.hits, ["/"])
            self.assertEqual(other.hits, [])
        finally:
            other.shutdown()
            other.server_close()
            other_thread.join(timeout=2)

    def test_cloudfront_headers_alone_do_not_prove_storage(self):
        from findstorage.custom_domains import _classify_response

        provider, evidence = _classify_response(
            {"server": "cloudflare", "x-cache": "Error from cloudfront", "via": "1.1 cloudfront"},
            "<Error><Code>AccessDenied</Code></Error>",
        )
        self.assertIsNone(provider)
        self.assertEqual(evidence, ())

    def test_s3_bucket_region_with_xml_identifies_masked_origin(self):
        from findstorage.custom_domains import _classify_response

        provider, evidence = _classify_response(
            {"server": "cloudflare", "x-amz-bucket-region": "ap-northeast-2"},
            "<Error><Code>AccessDenied</Code></Error>",
        )
        self.assertEqual(provider, "AWS S3")
        self.assertTrue(evidence)

    def test_provider_specific_header_takes_precedence_over_s3_compatibility(self):
        from findstorage.custom_domains import _classify_response

        provider, _ = _classify_response(
            {
                "server": "WasabiS3",
                "x-amz-bucket-region": "us-east-1",
                "x-amz-request-id": "request-123",
            },
            "<Error><Code>AccessDenied</Code></Error>",
        )
        self.assertEqual(provider, "Wasabi")

    def test_inconclusive_root_checks_one_referenced_asset_with_head(self):
        self.server.generic_root = True
        host = f"127.0.0.1:{self.server.server_port}"
        result = probe_storage_host(
            host,
            scheme="http",
            timeout=2.0,
            sample_url=f"http://{host}/image.jpg",
        )
        self.assertEqual(result.provider, "S3-compatible object storage")
        self.assertEqual(self.server.hits, ["/", "HEAD /image.jpg"])


class ScanIntegrationTests(unittest.TestCase):
    def test_provider_owned_assets_yield_one_origin_per_host(self):
        start = "https://example.com/"
        redirected = "https://example.com/home"
        pages = FetchResult(snapshots=[
            PageSnapshot(
                start,
                302,
                " ".join(
                    f"https://bucket.s3.amazonaws.com/images/{index}.jpg"
                    for index in range(15)
                ),
                redirect_to=redirected,
            ),
            PageSnapshot(
                redirected,
                200,
                " ".join([
                    "https://bucket.s3.amazonaws.com/images/banner.png",
                    "https://storage.googleapis.com/first-bucket/a.png",
                    "https://storage.googleapis.com/second-bucket/b.svg",
                ]),
            ),
        ])

        with patch("findstorage.scan.fetch_chain", return_value=pages):
            result = scan_site(start, custom_domains=False)

        self.assertEqual(
            [(match.provider, match.url, match.found_on, match.evidence) for match in result.matches],
            [
                (
                    "AWS S3",
                    "https://bucket.s3.amazonaws.com",
                    (start, redirected),
                    (),
                ),
                (
                    "Google Cloud Storage",
                    "https://storage.googleapis.com",
                    (redirected,),
                    (),
                ),
            ],
        )

    def test_https_is_preferred_when_http_url_appears_first(self):
        start = "https://mujikorea.co.kr/"
        assets = (
            "http://public.mujikorea.co.kr/assets/old.png",
            "https://public.mujikorea.co.kr/assets/new.png",
        )
        chain = FetchResult(snapshots=[PageSnapshot(start, 200, " ".join(assets))])
        schemes = []

        def fake_probe(host, *, scheme, **kwargs):
            schemes.append(scheme)
            return ProbeResult("AWS S3", ("storage header",)) if scheme == "https" else ProbeResult(None)

        with patch("findstorage.scan.fetch_chain", return_value=chain), patch(
            "findstorage.scan.probe_storage_host", side_effect=fake_probe
        ):
            result = scan_site(start)

        self.assertEqual(schemes, ["https"])
        self.assertEqual(
            [(match.provider, match.url, match.found_on, match.evidence) for match in result.matches],
            [("AWS S3", "https://public.mujikorea.co.kr", (start,), ("storage header",))],
        )

    def test_http_is_retried_when_https_is_inconclusive(self):
        start = "https://mujikorea.co.kr/"
        assets = (
            "http://public.mujikorea.co.kr/assets/old.png",
            "https://public.mujikorea.co.kr/assets/new.png",
        )
        chain = FetchResult(snapshots=[PageSnapshot(start, 200, " ".join(assets))])
        schemes = []

        def fake_probe(host, *, scheme, **kwargs):
            schemes.append(scheme)
            return ProbeResult("AWS S3", ("storage header",)) if scheme == "http" else ProbeResult(None)

        with patch("findstorage.scan.fetch_chain", return_value=chain), patch(
            "findstorage.scan.probe_storage_host", side_effect=fake_probe
        ):
            result = scan_site(start)

        self.assertEqual(schemes, ["https", "http"])
        self.assertEqual(
            [(match.provider, match.url, match.found_on, match.evidence) for match in result.matches],
            [("AWS S3", "http://public.mujikorea.co.kr", (start,), ("storage header",))],
        )

    def test_explicit_port_is_retained_for_probe(self):
        start = "https://mujikorea.co.kr/"
        asset = "https://public.mujikorea.co.kr:8443/assets/a.png"
        chain = FetchResult(snapshots=[PageSnapshot(start, 200, asset)])
        with patch("findstorage.scan.fetch_chain", return_value=chain), patch(
            "findstorage.scan.probe_storage_host",
            return_value=ProbeResult("MinIO", ("MinIO response header",)),
        ) as probe:
            result = scan_site(start)

        probe.assert_called_once()
        self.assertEqual(probe.call_args.args[0], "public.mujikorea.co.kr:8443")
        self.assertEqual(
            [(match.provider, match.url) for match in result.matches],
            [("MinIO", "https://public.mujikorea.co.kr:8443")],
        )

    def test_custom_storage_host_only_in_redirect_location_is_reported(self):
        start = "https://mujikorea.co.kr/"
        asset = "https://public.mujikorea.co.kr/assets/redirected.png"
        chain = FetchResult(snapshots=[
            PageSnapshot(start, 302, "", redirect_to=asset),
            PageSnapshot(asset, 200, ""),
        ])
        verified = ProbeResult("AWS S3", ("x-amz-request-id + x-amz-id-2",))
        with patch("findstorage.scan.fetch_chain", return_value=chain), patch(
            "findstorage.scan.probe_storage_host", return_value=verified
        ) as probe:
            result = scan_site(start)

        probe.assert_called_once()
        self.assertEqual(
            [(match.provider, match.url) for match in result.matches],
            [("AWS S3", "https://public.mujikorea.co.kr")],
        )
        self.assertIn(start, result.matches[0].found_on)

    def test_many_assets_on_one_custom_host_yield_one_origin(self):
        start = "https://mujikorea.co.kr/"
        redirected = "https://mujikorea.co.kr/home"
        assets = [
            f'<img src="https://public.mujikorea.co.kr/assets/{index}.png">'
            for index in range(30)
        ]
        pages = FetchResult(snapshots=[
            PageSnapshot(
                start, 302,
                " ".join(assets[:20])
                + ' <a href="https://blog.mujikorea.co.kr/article">blog</a> '
                + '<img src="https://public.mujikorea.co.kr.evil.test/file">lookalike</a>',
                redirect_to=redirected,
            ),
            PageSnapshot(
                redirected, 200,
                " ".join(assets[20:])
                + ' <img src="https://cdn.other.co.kr/file">external</a>',
            ),
        ])
        calls = []

        def fake_probe(host, **kwargs):
            calls.append(host)
            if host == "public.mujikorea.co.kr":
                return ProbeResult("AWS S3", ("x-amz-request-id + x-amz-id-2",))
            return ProbeResult(None, ())

        with patch("findstorage.scan.fetch_chain", return_value=pages) as fetch, patch(
            "findstorage.scan.probe_storage_host", side_effect=fake_probe
        ):
            result = scan_site(start)

        fetch.assert_called_once()
        self.assertEqual(Counter(calls), Counter({
            "public.mujikorea.co.kr": 1,
            "blog.mujikorea.co.kr": 1,
        }))
        self.assertEqual(
            [(match.provider, match.url, match.found_on, match.evidence) for match in result.matches],
            [(
                "AWS S3",
                "https://public.mujikorea.co.kr",
                (start, redirected),
                ("x-amz-request-id + x-amz-id-2",),
            )],
        )


if __name__ == "__main__":
    unittest.main()
