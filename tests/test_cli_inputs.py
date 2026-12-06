"""CLI input normalization and URL-list handling."""

from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from findstorage.cli import load_targets, main
from findstorage.scan import ScanResult


class TargetInputTests(unittest.TestCase):
    def test_direct_domains_default_to_https_and_deduplicate(self):
        self.assertEqual(
            load_targets([
                "mujikorea.co.kr",
                "https://mujikorea.co.kr",
                "example.com:8443/assets?size=1#preview",
                "https://example.com:8443/assets?size=1",
                "//cdn.example.com/logo.svg",
                "http://example.com",
            ]),
            [
                "https://mujikorea.co.kr",
                "https://example.com:8443/assets?size=1",
                "https://cdn.example.com/logo.svg",
                "http://example.com",
            ],
        )

    def test_file_lines_are_normalized_and_deduplicated_with_direct_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "targets.txt"
            path.write_text(
                "# URL list\n\n"
                "mujikorea.co.kr\n"
                "https://mujikorea.co.kr\n"
                "files.example.com/images/a.png\n"
                "http://legacy.example.com\n",
                encoding="utf-8-sig",
            )
            targets = load_targets(["mujikorea.co.kr", str(path)])

        self.assertEqual(
            targets,
            [
                "https://mujikorea.co.kr",
                "https://files.example.com/images/a.png",
                "http://legacy.example.com",
            ],
        )

    def test_main_passes_normalized_url_to_scanner(self):
        output = StringIO()
        with patch("findstorage.cli.scan_site", side_effect=lambda url, **_: ScanResult(url)) as scan:
            with redirect_stdout(output):
                exit_code = main(["mujikorea.co.kr", "--json"])

        self.assertEqual(exit_code, 0)
        self.assertEqual(json.loads(output.getvalue())[0]["input_url"], "https://mujikorea.co.kr")
        self.assertEqual(scan.call_args.args[0], "https://mujikorea.co.kr")

    def test_unsupported_scheme_and_missing_file_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            invalid_inputs = [
                "ftp://example.com",
                str(Path(directory) / "missing.txt"),
            ]
            for item in invalid_inputs:
                with self.subTest(item=item), self.assertRaises(ValueError):
                    load_targets([item])

    def test_file_error_includes_line_number(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "targets.txt"
            path.write_text("example.com\nftp://example.com\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, r"targets\.txt:2:"):
                load_targets([str(path)])


if __name__ == "__main__":
    unittest.main()
