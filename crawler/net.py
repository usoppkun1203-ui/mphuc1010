"""Networking layer: polite HTTP client + Playwright fallback.

A single ``Fetcher.fetch_html()`` tries a normal HTTP GET first and only
spins up a headless browser when the server blocks us (403/429/503) or
returns empty / JS-only HTML. Per-domain rate limiting and robots.txt are
enforced here so the rest of the pipeline stays oblivious.

Playwright's sync API is not thread-safe, so the browser context is stored
thread-locally: each worker thread lazily owns its own Chromium.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Optional
from urllib import robotparser
from urllib.parse import urlparse

import httpx
from tenacity import (
    retry, retry_if_exception_type, stop_after_attempt, wait_exponential,
)

from .config import AppConfig
from .core import domain_of, get_logger, is_http_url

log = get_logger("crawler.net")


@dataclass
class FetchResult:
    url: str
    final_url: str = ""
    status: int = 0
    content_type: str = ""
    text: str = ""
    ok: bool = False
    used_browser: bool = False
    error: str = ""


class RateLimiter:
    """Per-domain minimum interval between requests (thread-safe)."""

    def __init__(self, min_interval: float):
        self.min_interval = max(0.0, min_interval)
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, url: str) -> None:
        if self.min_interval <= 0:
            return
        host = domain_of(url) or url
        with self._lock:
            now = time.monotonic()
            delay = self.min_interval - (now - self._last.get(host, 0.0))
            if delay > 0:
                time.sleep(delay)
            self._last[host] = time.monotonic()


class RobotsCache:
    """Caches robots.txt parsers per host. Fails open (allow) on errors."""

    _MISSING = object()

    def __init__(self, client: "HttpClient", enabled: bool):
        self.client = client
        self.enabled = enabled
        self._cache: dict = {}
        self._lock = threading.Lock()

    def allowed(self, url: str, user_agent: str = "*") -> bool:
        if not self.enabled:
            return True
        parsed = urlparse(url)
        if not parsed.scheme:
            return True
        host = f"{parsed.scheme}://{parsed.netloc}"
        with self._lock:
            rp = self._cache.get(host, self._MISSING)
        if rp is self._MISSING:
            rp = self._load(host)
            with self._lock:
                self._cache[host] = rp
        if rp is None:
            return True
        try:
            return rp.can_fetch(user_agent, url)
        except Exception:
            return True

    def _load(self, host: str):
        try:
            resp = self.client.raw_get(f"{host}/robots.txt")
            if resp.status_code >= 400 or not resp.text:
                return None
            rp = robotparser.RobotFileParser()
            rp.parse(resp.text.splitlines())
            return rp
        except Exception:
            return None


class HttpClient:
    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self._ua_idx = 0
        self._ua_lock = threading.Lock()
        self.client = httpx.Client(
            follow_redirects=True,
            timeout=cfg.http.timeout,
            verify=cfg.http.verify_ssl,
            http2=True,
            headers={"Accept-Language": cfg.http.accept_language},
        )

    def _ua(self) -> str:
        uas = self.cfg.http.user_agents or ["Mozilla/5.0"]
        with self._ua_lock:
            ua = uas[self._ua_idx % len(uas)]
            self._ua_idx += 1
        return ua

    def headers(self, extra: Optional[dict] = None) -> dict:
        h = {
            "User-Agent": self._ua(),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,"
                      "image/avif,image/webp,*/*;q=0.8",
        }
        if extra:
            h.update(extra)
        return h

    def raw_get(self, url: str) -> httpx.Response:
        return self.client.get(url, headers=self.headers())

    def get(self, url: str) -> httpx.Response:
        @retry(
            reraise=True,
            stop=stop_after_attempt(max(1, self.cfg.http.max_retries)),
            wait=wait_exponential(multiplier=1, min=1, max=10),
            retry=retry_if_exception_type(
                (httpx.TransportError, httpx.TimeoutException)),
        )
        def _do():
            return self.client.get(url, headers=self.headers())

        return _do()

    def stream(self, url: str):
        """Return a streaming-GET context manager (used by the downloader)."""
        return self.client.stream("GET", url, headers=self.headers())

    def close(self):
        try:
            self.client.close()
        except Exception:
            pass


class BrowserFetcher:
    """Lazy, thread-local Playwright wrapper. Each thread owns a Chromium."""

    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self._local = threading.local()
        self._unavailable = False
        self._instances: list = []
        self._instances_lock = threading.Lock()

    def _context(self):
        if self._unavailable:
            return None
        ctx = getattr(self._local, "ctx", None)
        if ctx is not None:
            return ctx
        try:
            from playwright.sync_api import sync_playwright
        except Exception:
            log.warning(
                "Playwright not installed; browser fallback disabled. Run: "
                "pip install playwright && python -m playwright install chromium")
            self._unavailable = True
            return None
        try:
            pw = sync_playwright().start()
            browser = pw.chromium.launch(headless=self.cfg.browser.headless)
            kwargs = {
                "user_agent": (self.cfg.http.user_agents or ["Mozilla/5.0"])[0],
                "locale": "vi-VN",
            }
            if self.cfg.browser.storage_state:
                kwargs["storage_state"] = self.cfg.browser.storage_state
            ctx = browser.new_context(**kwargs)
            ctx.set_default_navigation_timeout(self.cfg.browser.nav_timeout * 1000)
            self._local.pw = pw
            self._local.browser = browser
            self._local.ctx = ctx
            with self._instances_lock:
                self._instances.append((pw, browser, ctx))
            return ctx
        except Exception as e:
            log.warning(f"Could not start Playwright Chromium: {e}")
            self._unavailable = True
            return None

    def fetch_html(self, url: str) -> Optional[str]:
        ctx = self._context()
        if ctx is None:
            return None
        page = None
        try:
            page = ctx.new_page()
            self._maybe_block(page)
            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_timeout(1200)
            return page.content()
        except Exception as e:
            log.debug(f"browser fetch failed {url}: {e}")
            return None
        finally:
            if page is not None:
                try:
                    page.close()
                except Exception:
                    pass

    def _maybe_block(self, page):
        kinds = set(self.cfg.browser.block_resources or [])
        if not kinds:
            return

        def _route(route):
            if route.request.resource_type in kinds:
                return route.abort()
            return route.continue_()

        try:
            page.route("**/*", _route)
        except Exception:
            pass

    def close(self):
        with self._instances_lock:
            for pw, browser, ctx in self._instances:
                for obj, meth in ((ctx, "close"), (browser, "close"), (pw, "stop")):
                    try:
                        getattr(obj, meth)()
                    except Exception:
                        pass
            self._instances.clear()


class Fetcher:
    """Unified fetch: HTTP first, browser fallback, robots + rate limiting."""

    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self.http = HttpClient(cfg)
        self.limiter = RateLimiter(cfg.http.rate_limit_seconds)
        self.robots = RobotsCache(self.http, cfg.http.respect_robots)
        self.browser = BrowserFetcher(cfg) if cfg.browser.enabled else None

    def allowed(self, url: str) -> bool:
        return self.robots.allowed(url)

    def fetch_html(self, url: str) -> FetchResult:
        if not is_http_url(url):
            return FetchResult(url=url, error="not-http")
        if not self.robots.allowed(url):
            return FetchResult(url=url, error="robots-disallow")
        self.limiter.wait(url)
        res = FetchResult(url=url)
        try:
            resp = self.http.get(url)
            res.status = resp.status_code
            res.final_url = str(resp.url)
            res.content_type = resp.headers.get("content-type", "")
            res.text = resp.text
            res.ok = resp.status_code < 400
        except Exception as e:
            res.error = str(e)

        if self._needs_browser(res) and self.browser is not None:
            html = self.browser.fetch_html(url)
            if html:
                res.text = html
                res.used_browser = True
                res.ok = True
                res.status = res.status or 200
                res.content_type = res.content_type or "text/html"
        return res

    def _needs_browser(self, res: FetchResult) -> bool:
        if res.status in set(self.cfg.browser.fallback_statuses):
            return True
        if res.error:
            return True
        if self.cfg.browser.fallback_on_empty_html and res.ok:
            ct = res.content_type or "text/html"
            if "html" in ct and len((res.text or "").strip()) < 600:
                return True
        return False

    def close(self):
        self.http.close()
        if self.browser is not None:
            self.browser.close()
