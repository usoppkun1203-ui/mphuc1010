"""Search providers for discovering candidate pages across the open web.

DuckDuckGo (HTML endpoint, no API key) is the default. Bing and Google CSE
are optional and activate only when their API keys are present in the
environment. All providers return a flat, de-duplicated list of SearchHit.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

from .config import AppConfig
from .core import get_logger, normalize_url
from .net import HttpClient

log = get_logger("crawler.search")


@dataclass
class SearchHit:
    url: str
    title: str = ""
    snippet: str = ""
    query: str = ""
    source: str = ""


def _ddg_decode(href: str) -> str:
    """DuckDuckGo wraps results as /l/?uddg=<encoded-url>."""
    try:
        p = urlparse(href)
        if p.path.startswith("/l/") or "uddg" in (p.query or ""):
            qs = parse_qs(p.query)
            if "uddg" in qs:
                return qs["uddg"][0]
    except Exception:
        pass
    return href


class DuckDuckGoProvider:
    name = "duckduckgo"
    ENDPOINT = "https://html.duckduckgo.com/html/"

    def __init__(self, client: HttpClient, cfg: AppConfig):
        self.client = client
        self.cfg = cfg

    def available(self) -> bool:
        return True

    def search(self, query: str, limit: int) -> list[SearchHit]:
        hits: list[SearchHit] = []
        try:
            resp = self.client.client.post(
                self.ENDPOINT,
                data={"q": query, "kl": self.cfg.search.region},
                headers=self.client.headers(
                    {"Content-Type": "application/x-www-form-urlencoded"}),
            )
            if resp.status_code >= 400:
                log.debug(f"DDG {resp.status_code} for {query!r}")
                return hits
            soup = BeautifulSoup(resp.text, "lxml")
            for a in soup.select("a.result__a"):
                href = _ddg_decode(a.get("href", ""))
                if not href.startswith("http"):
                    continue
                hits.append(SearchHit(
                    url=normalize_url(href),
                    title=a.get_text(" ", strip=True),
                    source=self.name))
                if len(hits) >= limit:
                    break
        except Exception as e:
            log.debug(f"DDG error for {query!r}: {e}")
        return hits


class BingProvider:
    name = "bing"
    ENDPOINT = "https://api.bing.microsoft.com/v7.0/search"

    def __init__(self, client: HttpClient, cfg: AppConfig):
        self.client = client
        self.cfg = cfg
        self.key = os.environ.get(cfg.search.bing_api_key_env, "")

    def available(self) -> bool:
        return bool(self.key)

    def search(self, query: str, limit: int) -> list[SearchHit]:
        if not self.key:
            return []
        hits: list[SearchHit] = []
        try:
            resp = self.client.client.get(
                self.ENDPOINT,
                params={"q": query, "count": min(50, limit), "mkt": "vi-VN"},
                headers={"Ocp-Apim-Subscription-Key": self.key},
            )
            data = resp.json()
            for item in data.get("webPages", {}).get("value", []):
                hits.append(SearchHit(
                    url=normalize_url(item.get("url", "")),
                    title=item.get("name", ""),
                    snippet=item.get("snippet", ""),
                    source=self.name))
        except Exception as e:
            log.debug(f"Bing error: {e}")
        return hits[:limit]


class GoogleCSEProvider:
    name = "google"
    ENDPOINT = "https://www.googleapis.com/customsearch/v1"

    def __init__(self, client: HttpClient, cfg: AppConfig):
        self.client = client
        self.cfg = cfg
        self.key = os.environ.get(cfg.search.google_api_key_env, "")
        self.cx = os.environ.get(cfg.search.google_cse_id_env, "")

    def available(self) -> bool:
        return bool(self.key and self.cx)

    def search(self, query: str, limit: int) -> list[SearchHit]:
        if not self.available():
            return []
        hits: list[SearchHit] = []
        try:
            start = 1
            while len(hits) < limit and start <= 91:
                resp = self.client.client.get(self.ENDPOINT, params={
                    "key": self.key, "cx": self.cx, "q": query,
                    "num": 10, "start": start, "hl": "vi"})
                items = resp.json().get("items", [])
                if not items:
                    break
                for it in items:
                    hits.append(SearchHit(
                        url=normalize_url(it.get("link", "")),
                        title=it.get("title", ""),
                        snippet=it.get("snippet", ""),
                        source=self.name))
                start += 10
        except Exception as e:
            log.debug(f"Google CSE error: {e}")
        return hits[:limit]


_PROVIDERS = {
    "duckduckgo": DuckDuckGoProvider,
    "bing": BingProvider,
    "google": GoogleCSEProvider,
}


def build_providers(client: HttpClient, cfg: AppConfig) -> list:
    providers: list = []
    for name in cfg.search.providers:
        cls = _PROVIDERS.get(name)
        if not cls:
            log.warning(f"Unknown search provider: {name}")
            continue
        prov = cls(client, cfg)
        if not prov.available():
            log.warning(f"Search provider '{name}' unavailable (no API key); skipping.")
            continue
        providers.append(prov)
    if not providers:
        providers.append(DuckDuckGoProvider(client, cfg))
    return providers


def search_all(client: HttpClient, cfg: AppConfig,
               queries: list[str]) -> list[SearchHit]:
    providers = build_providers(client, cfg)
    limit = cfg.search.max_results_per_query
    seen: set[str] = set()
    out: list[SearchHit] = []
    for q in queries:
        for prov in providers:
            for hit in prov.search(q, limit):
                if not hit.url or hit.url in seen:
                    continue
                seen.add(hit.url)
                hit.query = q
                out.append(hit)
    log.info(f"Search produced {len(out)} unique candidate URLs from "
             f"{len(queries)} queries.")
    return out
