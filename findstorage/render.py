"""Optional Playwright rendering of the landing page's main frame."""

from __future__ import annotations

from .fetch import FetchResult, PageSnapshot, validate_url


class HeadlessSession:
    def __init__(self):
        self._playwright = None
        self._browser = None
        self._context = None

    def __enter__(self) -> "HeadlessSession":
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Headless mode requires Playwright. Install with "
                "'python -m pip install findstorage[headless]' and "
                "'python -m playwright install chromium'."
            ) from exc
        self._playwright = sync_playwright().start()
        try:
            self._browser = self._playwright.chromium.launch(headless=True)
            self._context = self._browser.new_context()
        except Exception as exc:
            self._playwright.stop()
            raise RuntimeError(
                "Could not launch Chromium. Run 'python -m playwright install chromium'. "
                f"Details: {exc}"
            ) from exc
        return self

    def __exit__(self, exc_type, exc, traceback):
        if self._context is not None:
            self._context.close()
        if self._browser is not None:
            self._browser.close()
        if self._playwright is not None:
            self._playwright.stop()

    def render(
        self,
        url: str,
        *,
        timeout: float = 15.0,
        wait_ms: int = 1500,
        max_bytes: int = 5 * 1024 * 1024,
    ) -> FetchResult:
        """Inspect main-frame document responses and the final rendered DOM.

        The browser may load scripts and assets to render the page, but their
        response bodies are not scanned and no links are followed.
        """
        url = validate_url(url)
        if wait_ms < 0:
            raise ValueError("wait_ms cannot be negative")
        result = FetchResult()
        page = self._context.new_page()
        responses = []
        captured = []

        # A browser would normally load iframe documents and allow scripts to
        # open new tabs. Neither is part of the requested page or its main
        # frame redirect chain.
        page.add_init_script("window.open = () => null")

        def route_request(route):
            request = route.request
            try:
                headers = request.headers
                purpose = (headers.get("purpose", "") + " " + headers.get("sec-purpose", "")).lower()
                if "prefetch" in purpose or request.resource_type == "other":
                    route.abort()
                    return
                if request.resource_type == "document":
                    try:
                        frame = request.frame
                    except Exception:
                        # Popup navigation can start before its frame exists.
                        route.abort()
                        return
                    if frame != page.main_frame:
                        route.abort()
                        return
            except Exception:
                pass
            route.continue_()

        # A context route also intercepts popup navigation, which a page route
        # alone cannot catch before the popup is created.
        self._context.route("**/*", route_request)
        page.on("popup", lambda popup: popup.close())

        def on_response(response):
            try:
                request = response.request
                if request.resource_type == "document" and request.frame == page.main_frame:
                    responses.append(response)
            except Exception:
                pass

        page.on("response", on_response)

        def on_request_finished(request):
            try:
                if request.resource_type != "document" or request.frame != page.main_frame:
                    return
                response = request.response()
                if response is None:
                    return
                body = response.body()
                captured.append(PageSnapshot(
                    response.url, response.status,
                    body[:max_bytes].decode("utf-8", errors="replace"),
                    len(body) > max_bytes,
                ))
            except Exception:
                # The static pass retains HTTP redirect bodies if Chromium
                # does not expose them. Failed requests have no body.
                pass

        page.on("requestfinished", on_request_finished)
        try:
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=int(timeout * 1000))
                if wait_ms:
                    page.wait_for_timeout(wait_ms)
            except Exception as exc:
                result.error = f"browser navigation: {exc}"

            result.snapshots.extend(captured)
            captured_keys = {(snapshot.url, snapshot.status) for snapshot in captured}
            for response in responses:
                if (response.url, response.status) in captured_keys:
                    continue
                try:
                    body = response.body()
                    truncated = len(body) > max_bytes
                    text = body[:max_bytes].decode("utf-8", errors="replace")
                except Exception:
                    # Chromium generally does not expose 3xx response bodies.
                    # fetch_chain() captures those in the static pass.
                    text, truncated = "", False
                result.snapshots.append(
                    PageSnapshot(response.url, response.status, text, truncated)
                )
            try:
                dom = page.content()
                encoded = dom.encode("utf-8")
                truncated = len(encoded) > max_bytes
                result.snapshots.append(
                    PageSnapshot(
                        page.url, None,
                        encoded[:max_bytes].decode("utf-8", errors="replace"),
                        truncated,
                    )
                )
            except Exception as exc:
                result.error = result.error or f"could not read rendered DOM: {exc}"
            return result
        finally:
            page.close()
            self._context.unroute("**/*", route_request)
