"""Page extraction: turn fetched HTML into ExamPaper objects + follow links.

GenericExtractor works on any page: it scrapes anchors / iframes / embeds for
asset links (pdf/docx/doc/images/...), recognises Google Drive/Docs share
links, **Office-Online / Google document viewers** (the real file URL lives in
the `?src=` / `?url=` param), and "tải về"/"download" buttons; classifies the
page; and proposes *relevant* internal links to follow.

Image handling is deliberately conservative. Grabbing every ``<img>`` pulls in
logos, ad banners and related-post thumbnails, so images are harvested ONLY
when the page yielded no document/embed asset (a scan-only page), restricted to
the main content area, and filtered against a junk denylist.

Site adapters subclass it to refine a known repository:
  - ThuVienHocLieuExtractor — clean WordPress titles + officeapps iframes
  - VnDocExtractor          — strip "500+ ..." aggregator title prefixes
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote, urlparse

from bs4 import BeautifulSoup

from .classify import classify, is_answer_key
from .config import AppConfig
from .core import (
    DEFAULT_ALLOWED_EXTS, ExamPaper, ExtractResult, FileAsset, clean_text,
    domain_of, fold, guess_ext_from_url, normalize_url,
)
from .net import FetchResult

_DOWNLOAD_HINTS = ["tai ve", "tai xuong", "tai tai lieu", "download", "tai file",
                   "tai mien phi", "tai de", "xem va tai", "tai full"]

# Anchor text / URL fragments that mark a link worth following deeper.
_RELEVANT = ["de thi", "de-thi", "dethi", "tieng anh", "tieng-anh", "dap an",
             "dap-an", "kiem tra", "kiem-tra", "tuyen sinh", "tuyen-sinh",
             "tot nghiep", "tot-nghiep", "thi thu", "thi-thu", "de-on",
             "on tap", "on-tap", "lop-6", "lop-7", "lop-8", "lop-9",
             "lop 6", "lop 7", "lop 8", "lop 9", "lop-10", "lop-11", "lop-12",
             "thpt", "thcs", "hoc-ki", "hoc ki", "hoc-ky", "hoc ky",
             "quoc-gia", "quoc gia"]

_MAX_FOLLOW_PER_PAGE = 60

# --- image filtering -------------------------------------------------------- #
# URL substrings that mark an image as site chrome rather than exam content.
_IMG_JUNK = ("logo", "icon", "avatar", "banner", "sprite", "favicon", "emoji",
             "gravatar", "/themes/", "/theme/", "/plugins/", "/assets/",
             "/static/", "/ads/", "advert", "placeholder", "/crop/", "thumb",
             "/share", "noimage", "no-image", "/default")
_THUMB_DIM_RE = re.compile(r"[-_/](\d{2,3})x(\d{2,3})\.")        # 218x150, 350x200
_THUMB_SUFFIX_RE = re.compile(r"-\d{3}\.(?:png|jpe?g|webp|gif)$", re.IGNORECASE)
# Main-content containers (WordPress + common VN CMS) to scope <img> scraping.
_CONTENT_SELECTORS = ("article", ".entry-content", ".post-content",
                      ".td-post-content", ".article-content", ".article-detail",
                      ".content-detail", ".detail-content", ".single-content",
                      ".news-content", ".post-body", "#content", "main")
# When no content container is found, only keep images whose URL looks exam-ish.
_IMG_RELEVANT = ("de-thi", "dethi", "de_thi", "dap-an", "dapan", "scan",
                 "exam", "uploads", "kiem-tra")


def looks_like_asset(url: str, allowed_exts) -> str:
    ext = guess_ext_from_url(url)
    return ext if ext in allowed_exts else ""


def _looks_junk_image(url: str) -> bool:
    u = fold(url)
    if not u or u.startswith("data:"):
        return True
    if any(k in u for k in _IMG_JUNK):
        return True
    if _THUMB_SUFFIX_RE.search(url):
        return True
    m = _THUMB_DIM_RE.search(url)
    return bool(m and (int(m.group(1)) < 400 or int(m.group(2)) < 400))


def expand_drive_url(url: str) -> tuple[str, str]:
    """Map a Google Drive/Docs share URL to a direct-download URL + ext.

    Returns (download_url, ext); ("", "") if it is not a drive/docs link.
    """
    host = domain_of(url)
    if "drive.google.com" in host:
        m = re.search(r"/file/d/([A-Za-z0-9_-]+)", url)
        fid = m.group(1) if m else (parse_qs(urlparse(url).query).get("id") or [""])[0]
        if fid:
            return f"https://drive.google.com/uc?export=download&id={fid}", ""
    if "docs.google.com" in host:
        m = re.search(r"/document/d/([A-Za-z0-9_-]+)", url)
        if m:
            return f"https://docs.google.com/document/d/{m.group(1)}/export?format=docx", "docx"
        m = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", url)
        if m:
            return f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=xlsx", "xlsx"
        m = re.search(r"/presentation/d/([A-Za-z0-9_-]+)", url)
        if m:
            return f"https://docs.google.com/presentation/d/{m.group(1)}/export/pptx", "pptx"
    return "", ""


def unwrap_viewer_url(url: str) -> tuple[str, str]:
    """Recover the underlying file URL from an online document viewer.

    Handles Office Online (`view.officeapps.live.com/op/embed.aspx?src=...`)
    and Google's `docs.google.com/viewer?url=...` / `/gview?url=...`. Returns
    (file_url, ext); ("", "") when the URL is not a recognised viewer.
    """
    host = domain_of(url)
    p = urlparse(url)
    if "view.officeapps.live.com" in host:
        src = (parse_qs(p.query).get("src") or [""])[0]
    elif "docs.google.com" in host and ("/viewer" in p.path or "/gview" in p.path):
        src = (parse_qs(p.query).get("url") or [""])[0]
    else:
        return "", ""
    if not src:
        return "", ""
    real = unquote(src)
    return real, guess_ext_from_url(real)


def _is_relevant(url: str, text: str) -> bool:
    blob = fold(url + " " + text)
    if any(k in blob for k in _RELEVANT):
        return True
    return bool(re.search(r"20[1-3][0-9]", blob))


class BaseExtractor:
    name = "base"
    domains: tuple[str, ...] = ()

    def matches(self, url: str) -> bool:
        host = domain_of(url)
        return any(d in host for d in self.domains)

    def extract(self, fetched: FetchResult, cfg: AppConfig) -> ExtractResult:
        raise NotImplementedError


class GenericExtractor(BaseExtractor):
    name = "generic"

    def matches(self, url: str) -> bool:
        # No domains => catch-all (generic). Subclasses set `domains` to scope
        # themselves to a site; otherwise they would swallow every URL.
        if not self.domains:
            return True
        return any(d in domain_of(url) for d in self.domains)

    def extract(self, fetched: FetchResult, cfg: AppConfig) -> ExtractResult:
        if not fetched.ok or not fetched.text:
            return ExtractResult()
        if "html" not in (fetched.content_type or "text/html"):
            return ExtractResult()

        base = fetched.final_url or fetched.url
        soup = BeautifulSoup(fetched.text, "lxml")
        title = self._title(soup)
        page_text = clean_text(soup.get_text(" ", strip=True))[:4000]
        allowed = set(cfg.download.allowed_exts or DEFAULT_ALLOWED_EXTS)

        link_assets, follow = self._scan_links(soup, base, allowed)
        embed_assets = self._scan_embeds(soup, base, allowed)
        assets = link_assets + embed_assets
        # Images are noisy (logos, related-post thumbnails). Only harvest <img>
        # when the page produced NO document/embed asset — i.e. a scan-only page.
        if cfg.download.capture_images and not assets:
            assets = self._scan_images(soup, base, allowed)

        if not assets:
            return ExtractResult(papers=[], follow_links=follow)

        cls = classify(title, page_text, base)
        paper = ExamPaper(
            page_url=base,
            source_site=domain_of(base),
            title=title or page_text[:80],
            text_snippet=page_text[:300],
            level=cls.level,
            exam_type=cls.exam_type,
            year=cls.year,
            is_answer_key=cls.is_answer_key,
            assets=assets,
        )
        paper.meta["confidence"] = cls.confidence
        paper.meta["is_english"] = cls.is_english
        return ExtractResult(papers=[paper], follow_links=follow)

    # -- helpers ----------------------------------------------------------- #
    def _title(self, soup) -> str:
        for sel in ("h1", "title"):
            el = soup.find(sel)
            if el and el.get_text(strip=True):
                return clean_text(el.get_text(" ", strip=True))
        og = soup.find("meta", property="og:title")
        if og and og.get("content"):
            return clean_text(og["content"])
        return ""

    def _scan_links(self, soup, base, allowed):
        assets: list[FileAsset] = []
        follow: list[str] = []
        seen_assets: set[str] = set()
        for a in soup.find_all("a", href=True):
            raw = a.get("href", "").strip()
            if not raw or raw.startswith(("#", "mailto:", "javascript:", "tel:")):
                continue
            url = normalize_url(raw, base)
            if not url.startswith("http"):
                continue
            text = a.get_text(" ", strip=True)
            ftext = fold(text)
            ext = looks_like_asset(url, allowed)
            drive_url, drive_ext = expand_drive_url(url)
            viewer_url, viewer_ext = unwrap_viewer_url(url)

            if ext:
                self._add_asset(assets, seen_assets, url, ext, text)
            elif drive_url:
                self._add_asset(assets, seen_assets, drive_url, drive_ext, text)
            elif viewer_url:
                self._add_asset(assets, seen_assets, viewer_url, viewer_ext, text)
            elif any(h in ftext for h in _DOWNLOAD_HINTS) or _is_relevant(url, text):
                if len(follow) < _MAX_FOLLOW_PER_PAGE:
                    follow.append(url)
        return assets, follow

    def _scan_embeds(self, soup, base, allowed):
        """iframe/embed/object — real document embeds (drive / officeapps / file)."""
        assets: list[FileAsset] = []
        seen: set[str] = set()
        for tag, attr in (("iframe", "src"), ("embed", "src"), ("object", "data")):
            for el in soup.find_all(tag):
                raw = (el.get(attr) or "").strip()
                if not raw:
                    continue
                url = normalize_url(raw, base)
                if not url.startswith("http"):
                    continue
                drive_url, drive_ext = expand_drive_url(url)
                if drive_url:
                    self._add_asset(assets, seen, drive_url, drive_ext, "")
                    continue
                viewer_url, viewer_ext = unwrap_viewer_url(url)
                if viewer_url:
                    self._add_asset(assets, seen, viewer_url, viewer_ext, "")
                    continue
                ext = looks_like_asset(url, allowed)
                if ext:
                    self._add_asset(assets, seen, url, ext, "")
        return assets

    def _scan_images(self, soup, base, allowed):
        """Conservative <img> harvest for scan-only pages.

        Scoped to the main content container when one is found; otherwise the
        image URL must look exam-related. Junk (logos/thumbnails/ads) dropped.
        """
        root = None
        for sel in _CONTENT_SELECTORS:
            node = soup.select_one(sel)
            if node is not None:
                root = node
                break
        scope = root if root is not None else soup

        assets: list[FileAsset] = []
        seen: set[str] = set()
        for img in scope.find_all("img"):
            raw = (img.get("src") or img.get("data-src") or
                   img.get("data-original") or img.get("data-lazy-src") or "").strip()
            if not raw:
                continue
            url = normalize_url(raw, base)
            if not url.startswith("http"):
                continue
            if guess_ext_from_url(url) not in allowed:
                continue
            if _looks_junk_image(url):
                continue
            if root is None and not any(k in fold(url) for k in _IMG_RELEVANT):
                continue
            self._add_asset(assets, seen, url, "", img.get("alt") or "")
        return assets

    def _add_asset(self, assets, seen, url, ext, text):
        if not url or url in seen:
            return
        seen.add(url)
        assets.append(FileAsset(
            url=url,
            ext=ext or guess_ext_from_url(url),
            is_answer_key=is_answer_key(text) if text else False,
        ))


# --- site adapters ---------------------------------------------------------- #
_COUNT_PREFIX_RE = re.compile(r"^\s*\d+\s*\+\s*")   # "500+ Đề thi..." -> "Đề thi..."


class ThuVienHocLieuExtractor(GenericExtractor):
    """thuvienhoclieu.com: clean WordPress titles + Office-Online embeds.

    The underlying file URL is recovered by unwrap_viewer_url() from the
    `view.officeapps.live.com/op/embed.aspx?src=...` iframe, so even pages
    whose visible download anchor is missing still yield the .doc/.docx.
    """
    name = "thuvienhoclieu"
    domains = ("thuvienhoclieu.com",)

    def _title(self, soup) -> str:
        og = soup.find("meta", property="og:title")
        if og and og.get("content"):
            return clean_text(og["content"])
        return super()._title(soup)


class VnDocExtractor(GenericExtractor):
    """vndoc.com: strip aggregator count prefixes from titles.

    Note: VnDoc serves its "Tải về" buttons via JS, so direct file links are
    rarely in the static HTML — enable the Playwright fallback (and follow the
    per-exam article links, which GenericExtractor already does) to reach them.
    """
    name = "vndoc"
    domains = ("vndoc.com",)

    def _title(self, soup) -> str:
        return _COUNT_PREFIX_RE.sub("", super()._title(soup)).strip()


_SITE_EXTRACTORS: list[BaseExtractor] = [
    ThuVienHocLieuExtractor(),
    VnDocExtractor(),
]
_GENERIC = GenericExtractor()


def get_extractor(url: str) -> BaseExtractor:
    for ex in _SITE_EXTRACTORS:
        if ex.matches(url):
            return ex
    return _GENERIC
