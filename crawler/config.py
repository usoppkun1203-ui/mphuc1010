"""Configuration: dataclasses, baked-in defaults, YAML loader.

Everything has a sensible default so the tool runs with zero config. A
config.yaml (if present) is shallow-merged on top of the defaults; CLI
flags then override individual fields.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

try:
    import yaml
except Exception:  # pragma: no cover
    yaml = None

from .core import DEFAULT_ALLOWED_EXTS


# Big Vietnamese exam repositories worth dedicated `site:` searches, plus a
# few social surfaces. Discovery is NOT limited to these — open web search
# runs too — but these get extra targeted queries.
DEFAULT_SITE_SEARCH_DOMAINS = [
    "vndoc.com",
    "download.vn",
    "thuvienhoclieu.com",
    "tuyensinh247.com",
    "hoc247.net",
    "vietjack.com",
    "loigiaihay.com",
    "hoatieu.vn",
    "tailieu.vn",
    "123docz.net",
    "thi247.com",
    "moon.vn",
    "violet.vn",
    "doctailieu.com",
    "tech12h.com",
    "hocmai.vn",
    "moet.gov.vn",        # Bo GD&DT — de chinh thuc / de minh hoa
    "facebook.com",       # public posts / groups (best-effort, see README)
    "t.me",               # public telegram channels
    "scribd.com",
]

# Domains never worth following links into (noise / login walls / infinite).
DEFAULT_DENY_DOMAINS = [
    "youtube.com", "youtu.be", "tiktok.com", "google.com",
    "accounts.google.com", "support.google.com", "play.google.com",
    "apps.apple.com", "instagram.com", "twitter.com", "x.com",
    "pinterest.com", "wikipedia.org", "zalo.me",
]


@dataclass
class HttpConfig:
    timeout: float = 30.0
    max_retries: int = 3
    rate_limit_seconds: float = 1.5     # min delay between hits to one domain
    verify_ssl: bool = True
    respect_robots: bool = True
    accept_language: str = "vi,en;q=0.8"
    user_agents: list[str] = field(default_factory=lambda: [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
        "(KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    ])


@dataclass
class BrowserConfig:
    enabled: bool = True                # Playwright fallback on/off
    headless: bool = True
    nav_timeout: float = 45.0
    fallback_statuses: list[int] = field(default_factory=lambda: [403, 429, 503])
    fallback_on_empty_html: bool = True
    block_resources: list[str] = field(default_factory=lambda: ["font", "media"])
    # Path to a Playwright storage_state.json (logged-in cookies) — lets the
    # browser reach public social posts behind soft login walls.
    storage_state: str = ""


@dataclass
class SearchConfig:
    providers: list[str] = field(default_factory=lambda: ["duckduckgo"])
    max_results_per_query: int = 30
    region: str = "vn-vi"
    # API-based providers read keys from these environment variables.
    bing_api_key_env: str = "BING_API_KEY"
    google_api_key_env: str = "GOOGLE_API_KEY"
    google_cse_id_env: str = "GOOGLE_CSE_ID"


@dataclass
class DownloadConfig:
    output_dir: str = "output"
    max_file_mb: float = 80.0
    allowed_exts: list[str] = field(default_factory=lambda: list(DEFAULT_ALLOWED_EXTS))
    skip_existing: bool = True
    write_sidecar: bool = True          # write <file>.meta.json beside each file
    min_image_kb: float = 30.0          # ignore tiny images (icons/logos/thumbs)
    capture_images: bool = True         # harvest <img> scans (filtered) ONLY on
                                        # pages that yielded no document asset


@dataclass
class CrawlConfig:
    years_back: int = 5
    years: list[int] = field(default_factory=list)    # explicit override list
    current_year: Optional[int] = None                # override "now"
    levels: list[str] = field(default_factory=lambda: ["THCS", "THPT"])
    exam_types: list[str] = field(default_factory=lambda: [
        "giua_ky", "cuoi_ky", "tuyen_sinh_10", "tn_thpt", "thpt_qg",
    ])
    include_answer_keys: bool = True
    english_only: bool = True
    require_year_match: bool = False    # drop papers whose year is outside window
    max_pages: int = 400                # hard cap on pages fetched
    max_depth: int = 2                  # link-follow depth from each seed/hit
    concurrency: int = 6
    seed_urls: list[str] = field(default_factory=list)
    site_search_domains: list[str] = field(
        default_factory=lambda: list(DEFAULT_SITE_SEARCH_DOMAINS))
    allow_domains: list[str] = field(default_factory=list)   # empty = allow all
    deny_domains: list[str] = field(
        default_factory=lambda: list(DEFAULT_DENY_DOMAINS))
    extra_queries: list[str] = field(default_factory=list)
    max_queries: int = 120


@dataclass
class AppConfig:
    log_level: str = "INFO"
    http: HttpConfig = field(default_factory=HttpConfig)
    browser: BrowserConfig = field(default_factory=BrowserConfig)
    search: SearchConfig = field(default_factory=SearchConfig)
    download: DownloadConfig = field(default_factory=DownloadConfig)
    crawl: CrawlConfig = field(default_factory=CrawlConfig)

    def resolve_years(self) -> list[int]:
        if self.crawl.years:
            return sorted(set(self.crawl.years))
        cur = self.crawl.current_year or datetime.now().year
        n = max(1, self.crawl.years_back)
        return list(range(cur - n + 1, cur + 1))


_SECTION_TYPES = {
    "http": HttpConfig,
    "browser": BrowserConfig,
    "search": SearchConfig,
    "download": DownloadConfig,
    "crawl": CrawlConfig,
}


def _merge_section(cls, data: dict):
    base = cls()
    for k, v in (data or {}).items():
        if hasattr(base, k):
            setattr(base, k, v)
    return base


def load_config(path: Optional[str] = None) -> AppConfig:
    """Load config from YAML if given/exists, else return defaults."""
    cfg = AppConfig()
    if not path:
        return cfg
    p = Path(path)
    if not p.exists():
        return cfg
    if yaml is None:  # pragma: no cover
        raise RuntimeError("PyYAML is required to read a config file")
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if "log_level" in raw:
        cfg.log_level = raw["log_level"]
    for key, cls in _SECTION_TYPES.items():
        if key in raw and isinstance(raw[key], dict):
            setattr(cfg, key, _merge_section(cls, raw[key]))
    return cfg
