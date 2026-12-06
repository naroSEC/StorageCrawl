"""Command line interface for FindStorage."""

from __future__ import annotations

import argparse
from contextlib import nullcontext
from dataclasses import asdict
import ipaddress
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from . import __version__
from .fetch import validate_url
from .render import HeadlessSession
from .scan import scan_site


_FILE_EXTENSIONS = {".txt", ".csv", ".tsv", ".list"}
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.IGNORECASE)


def _plausible_host(host: str) -> bool:
    host = host.rstrip(".")
    if host.lower() == "localhost":
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    if "." not in host:
        return False
    try:
        ascii_host = host.encode("idna").decode("ascii")
    except UnicodeError:
        return False
    return all(_HOST_LABEL.fullmatch(label) for label in ascii_host.split("."))


def normalize_input_url(value: str) -> str:
    """Accept a user URL with or without a scheme, defaulting to HTTPS."""
    value = value.strip()
    if not value:
        raise ValueError("empty URL")
    if value.startswith("//"):
        candidate = "https:" + value
        added_scheme = True
    elif "://" in value:
        candidate = value
        added_scheme = False
    else:
        if "\\" in value or value.startswith(("/", ".")):
            raise ValueError(f"not a valid URL: {value!r}")
        authority = re.split(r"[/?#]", value, maxsplit=1)[0]
        if Path(authority).suffix.lower() in _FILE_EXTENSIONS:
            raise ValueError(f"file not found: {value!r}")
        candidate = "https://" + value
        added_scheme = True
    normalized = validate_url(candidate)
    parsed = urlsplit(normalized)
    if added_scheme and (parsed.username or parsed.password or not _plausible_host(parsed.hostname or "")):
        raise ValueError(f"not a valid URL: {value!r}")
    return normalized


def load_targets(inputs: list[str]) -> list[str]:
    """Read URL arguments and UTF-8 URL-list files, preserving first use."""
    targets: dict[str, None] = {}
    for item in inputs:
        item = item.strip()
        if "://" in item or item.startswith("//"):
            targets[normalize_input_url(item)] = None
            continue
        path = Path(item)
        if not path.is_file():
            targets[normalize_input_url(item)] = None
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            url = line.strip()
            if not url or url.startswith("#"):
                continue
            try:
                targets[normalize_input_url(url)] = None
            except ValueError as exc:
                raise ValueError(f"{path}:{number}: {exc}") from exc
    return list(targets)


def _print_result(result) -> None:
    print(result.input_url)
    for visit in result.visited:
        status = visit["status"] if visit["status"] is not None else "DOM"
        print(f"  visited [{status}] {visit['url']}")
    for match in result.matches:
        print(f"  {match.provider}: {match.url}")
        for evidence in match.evidence:
            print(f"    evidence: {evidence}")
        for source in match.found_on:
            print(f"    found on: {source}")
    if not result.matches:
        print("  no storage addresses found")
    for page in result.truncated_pages:
        print(f"  warning: response truncated at --max-bytes: {page}", file=sys.stderr)
    for error in result.errors:
        print(f"  warning: {error}", file=sys.stderr)
    for warning in result.probe_warnings:
        print(f"  warning: {warning}", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="findstorage",
        description="Find storage URLs in landing pages, redirects, and verified same-site storage hosts.",
    )
    parser.add_argument("inputs", nargs="+", help="URL(s), with optional scheme, or UTF-8 URL-list file(s)")
    parser.add_argument("--headless", action="store_true", help="also inspect the rendered main page with Chromium")
    parser.add_argument("--json", action="store_true", help="write a JSON array with one result per input URL")
    parser.add_argument("--timeout", type=float, default=15.0, help="seconds per request (default: 15)")
    parser.add_argument("--max-redirects", type=int, default=10, help="redirect hop limit (default: 10)")
    parser.add_argument("--max-bytes", type=int, default=5 * 1024 * 1024, help="body byte limit per page")
    parser.add_argument("--wait-ms", type=int, default=1500, help="render wait in milliseconds (default: 1500)")
    parser.add_argument("--no-custom-domains", action="store_true", help="skip same-site storage host checks")
    parser.add_argument("--max-hosts", type=int, default=100, help="same-site host probe limit (default: 100)")
    parser.add_argument("--probe-timeout", type=float, default=5.0, help="seconds per host probe (default: 5)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if (args.timeout <= 0 or args.max_redirects < 0 or args.max_bytes <= 0
            or args.wait_ms < 0 or args.max_hosts < 0 or args.probe_timeout <= 0):
        parser.error("timeouts and --max-bytes must be positive; redirects, wait and max-hosts must be nonnegative")
    try:
        targets = load_targets(args.inputs)
    except (ValueError, OSError, UnicodeError) as exc:
        parser.error(str(exc))
    if not targets:
        parser.error("no URLs found in inputs")

    failed = False
    results = []
    try:
        session = HeadlessSession() if args.headless else nullcontext(None)
        with session as renderer:
            for url in targets:
                result = scan_site(
                    url, timeout=args.timeout, max_redirects=args.max_redirects,
                    max_bytes=args.max_bytes, renderer=renderer, wait_ms=args.wait_ms,
                    custom_domains=not args.no_custom_domains,
                    max_hosts=args.max_hosts, probe_timeout=args.probe_timeout,
                )
                results.append(result)
                if not args.json:
                    _print_result(result)
                failed |= bool(result.errors)
    except RuntimeError as exc:
        print(f"findstorage: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps([asdict(result) for result in results], ensure_ascii=False, indent=2))
    return 1 if failed else 0
