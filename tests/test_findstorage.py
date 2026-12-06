"""Behavioural tests for the single-page storage scanner."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from findstorage.extract import extract_storage_urls
from findstorage.fetch import fetch_chain
from findstorage.scan import scan_site


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _require_chromium(test: unittest.TestCase) -> None:
    try:
        from playwright.sync_api import Error as PlaywrightError, sync_playwright
    except ImportError:
        test.skipTest("optional Playwright package is not installed")

    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except PlaywrightError as exc:
            if "Executable doesn't exist" in str(exc):
                test.skipTest("Playwright Chromium executable is not installed")
            raise
        browser.close()


class _SiteHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - BaseHTTPRequestHandler API
        self.server.hits[self.path] += 1

        if self.path == "/start":
            body = (
                b'<a href="/nested">next page</a>'
                b'<script src="/asset.js"></script>'
                b'https://first-bucket.s3.amazonaws.com/from-redirect'
            )
            self.send_response(302)
            self.send_header("Location", "/final")
        elif self.path == "/redirect-storage":
            body = b""
            self.send_response(302)
            self.send_header(
                "Location", "https://redirect-bucket.s3.amazonaws.com/object.txt"
            )
        elif self.path == "/final":
            body = (
                b'<a href="/nested">next page</a>'
                b'<script src="/asset.js"></script>'
                b'https://example.blob.core.windows.net/container/final.txt'
            )
            self.send_response(200)
        elif self.path == "/other":
            body = b"https://storage.googleapis.com/other-bucket/file.txt"
            self.send_response(200)
        elif self.path == "/dynamic":
            body = (
                b'<a href="/nested">linked page</a>'
                b'<iframe src="/nested"></iframe><div id="output"></div>'
                b'<script>setTimeout(() => {'
                b'const scheme = "https://";'
                b'const host = "dynamic-bucket." + "s3.amazonaws.com";'
                b'document.getElementById("output").textContent = '
                b'scheme + host + "/rendered.png";'
                b'}, 50);</script>'
            )
            self.send_response(200)
        elif self.path == "/js-start":
            body = b'<script>setTimeout(() => location.href = "/js-middle", 20)</script>'
            self.send_response(200)
        elif self.path == "/js-middle":
            body = (
                b'https://storage.googleapis.com/intermediate-bucket/only-there.png'
                b'<script>setTimeout(() => location.href = "/js-final", 20)</script>'
            )
            self.send_response(200)
        elif self.path == "/js-final":
            body = b"<p>Last page has no storage address.</p>"
            self.send_response(200)
        elif self.path == "/prefetch":
            body = b'<link rel="prefetch" href="/nested"><p>Main page</p>'
            self.send_response(200)
        elif self.path == "/popup":
            body = (
                b'<a id="next" href="/nested" target="_blank">linked page</a>'
                b'<script>setTimeout(() => '
                b'document.getElementById("next").click(), 50)</script>'
            )
            self.send_response(200)
        elif self.path == "/nested":
            body = b"https://must-not-appear.storage.googleapis.com/object"
            self.send_response(200)
        elif self.path == "/asset.js":
            body = b"const secret = 'https://must-not-appear.s3.amazonaws.com/js';"
            self.send_response(200)
        else:
            body = b"not found"
            self.send_response(404)

        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


class LocalSite(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _SiteHandler)
        self.server.hits = Counter()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class ExtractionTests(unittest.TestCase):
    def test_recognizes_major_provider_hosts(self):
        examples = [
            "https://my-bucket.s3.us-east-1.amazonaws.com/a.png",
            "https://storage.googleapis.com/my-bucket/a.png",
            "https://account.r2.cloudflarestorage.com/my-bucket/a.png",
            "https://account.blob.core.windows.net/container/a.png",
            "https://objectstorage.us-ashburn-1.oraclecloud.com/n/ns/b/bucket/o/a.png",
            "https://my-bucket.nyc3.digitaloceanspaces.com/a.png",
            "https://my-bucket.oss-cn-hangzhou.aliyuncs.com/a.png",
            "https://kr.object.ncloudstorage.com/my-bucket/a.png",
            "https://f000.backblazeb2.com/file/my-bucket/a.png",
        ]
        matches = extract_storage_urls("\n".join(examples))
        found = {match.url for match in matches}
        self.assertEqual(found, set(examples))
        self.assertTrue(all(match.provider for match in matches))

    def test_decodes_common_escapes_and_deduplicates(self):
        source = (
            '"https:\\/\\/bucket.s3.amazonaws.com\\/a.png" '
            '"https://bucket.s3.amazonaws.com/a.png" '
            '<img src="//storage.googleapis.com/photos/cat&amp;dog.png">'
        )
        matches = extract_storage_urls(source)
        hosts = [urlsplit(match.url).hostname for match in matches]
        self.assertEqual(hosts.count("bucket.s3.amazonaws.com"), 1)
        self.assertIn("storage.googleapis.com", hosts)

    def test_rejects_lookalike_domains(self):
        source = " ".join(
            [
                "https://bucket.s3.amazonaws.com.evil.test/object",
                "https://storage.googleapis.com.evil.test/bucket/object",
                "https://account.blob.core.windows.net.evil.test/container/object",
            ]
        )
        self.assertEqual(extract_storage_urls(source), [])


class FetchTests(LocalSite):
    def test_empty_redirect_location_is_reported_without_following(self):
        result = scan_site(self.base_url + "/redirect-storage", max_redirects=0)
        self.assertTrue(result.errors)
        self.assertEqual(
            [(match.provider, match.url, match.found_on) for match in result.matches],
            [
                (
                    "AWS S3",
                    "https://redirect-bucket.s3.amazonaws.com/object.txt",
                    (self.base_url + "/redirect-storage",),
                )
            ],
        )
        self.assertEqual(self.server.hits, Counter({"/redirect-storage": 1}))

    def test_keeps_redirect_and_destination_bodies_without_crawling(self):
        result = fetch_chain(self.base_url + "/start")
        self.assertIsNone(result.error)
        self.assertEqual([snapshot.status for snapshot in result.snapshots], [302, 200])
        self.assertEqual(
            [urlsplit(snapshot.url).path for snapshot in result.snapshots],
            ["/start", "/final"],
        )
        self.assertIn("first-bucket.s3.amazonaws.com", result.snapshots[0].text)
        self.assertIn("example.blob.core.windows.net", result.snapshots[1].text)
        self.assertEqual(self.server.hits, Counter({"/start": 1, "/final": 1}))

    def test_cli_reads_file_once_per_unique_url(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            targets = Path(tmp_dir) / "targets.txt"
            targets.write_text(
                f"{self.base_url}/start\n\n{self.base_url}/start\n{self.base_url}/other\n",
                encoding="utf-8-sig",
            )
            completed = subprocess.run(
                [sys.executable, "-m", "findstorage", str(targets), "--json"],
                cwd=PROJECT_ROOT,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        parsed = json.loads(completed.stdout)
        output = json.dumps(parsed)
        self.assertIn("first-bucket.s3.amazonaws.com", output)
        self.assertIn("example.blob.core.windows.net", output)
        self.assertIn("storage.googleapis.com", output)
        self.assertNotIn("must-not-appear", output)
        self.assertEqual(
            self.server.hits, Counter({"/start": 1, "/final": 1, "/other": 1})
        )

    def test_headless_finds_js_rendered_address_without_following_links(self):
        _require_chromium(self)

        completed = subprocess.run(
            [
                sys.executable, "-m", "findstorage", self.base_url + "/dynamic",
                "--headless", "--wait-ms", "300", "--json",
            ],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        output = json.dumps(json.loads(completed.stdout))
        self.assertIn("https://dynamic-bucket.s3.amazonaws.com/rendered.png", output)
        self.assertEqual(self.server.hits["/nested"], 0)
        self.assertGreaterEqual(self.server.hits["/dynamic"], 1)

    def test_headless_scans_intermediate_js_redirect_document(self):
        _require_chromium(self)

        completed = subprocess.run(
            [
                sys.executable, "-m", "findstorage", self.base_url + "/js-start",
                "--headless", "--wait-ms", "500", "--json",
            ],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)[0]
        expected = "https://storage.googleapis.com/intermediate-bucket/only-there.png"
        middle = self.base_url + "/js-middle"
        self.assertTrue(
            any(match["url"] == expected and middle in match["found_on"]
                for match in result["matches"]),
            result,
        )
        self.assertIn(self.base_url + "/js-final", [visit["url"] for visit in result["visited"]])

    def test_headless_does_not_request_prefetched_or_popup_link(self):
        _require_chromium(self)

        for path in ("/prefetch", "/popup"):
            with self.subTest(path=path):
                self.server.hits.clear()
                completed = subprocess.run(
                    [
                        sys.executable, "-m", "findstorage", self.base_url + path,
                        "--headless", "--wait-ms", "500", "--json",
                    ],
                    cwd=PROJECT_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )

                self.assertEqual(completed.returncode, 0, completed.stderr)
                result = json.loads(completed.stdout)[0]
                self.assertGreaterEqual(self.server.hits[path], 1)
                self.assertEqual(self.server.hits["/nested"], 0, result)
                self.assertNotIn(
                    self.base_url + "/nested",
                    [visit["url"] for visit in result["visited"]],
                )


if __name__ == "__main__":
    unittest.main()
