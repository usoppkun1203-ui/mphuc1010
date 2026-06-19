"""Core models, constants and small shared helpers.

Dependency-light foundation shared by every layer of the crawler
(discovery, extraction, download, manifest). Kept free of network code so
the pure logic (classification, path building) stays unit-testable.
"""
from __future__ import annotations

import hashlib
import logging
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from urllib.parse import urldefrag, urljoin, urlparse, urlunparse

from slugify import slugify

try:  # rich is optional; fall back to stdlib logging if missing
    from rich.logging import RichHandler
    _HAS_RICH = True
except Exception:  # pragma: no cover
    _HAS_RICH = False


# --------------------------------------------------------------------------- #
# Domain enums / constants
# --------------------------------------------------------------------------- #
class SchoolLevel(str, Enum):
    THCS = "THCS"          # cap 2  (lop 6-9)
    THPT = "THPT"          # cap 3  (lop 10-12)
    UNKNOWN = "UNKNOWN"


class ExamType(str, Enum):
    GIUA_KY = "giua_ky"              # giua hoc ky 1/2
    CUOI_KY = "cuoi_ky"              # cuoi hoc ky / hoc ky
    TUYEN_SINH_10 = "tuyen_sinh_10"  # thi vao lop 10 ("tot nghiep THCS")
    TN_THPT = "tn_thpt"              # tot nghiep THPT
    THPT_QG = "thpt_qg"              # THPT Quoc gia
    KHAO_SAT = "khao_sat"            # khao sat chat luong / thi thu
    UNKNOWN = "unknown"


SUBJECT_ENGLISH = "tieng_anh"

ASSET_STATUS_PENDING = "pending"
ASSET_STATUS_DOWNLOADED = "downloaded"
ASSET_STATUS_SKIPPED = "skipped"
ASSET_STATUS_FAILED = "failed"
ASSET_STATUS_DUPLICATE = "duplicate"

# File extensions we treat as exam material.
DOC_EXTS = {"pdf", "doc", "docx", "ppt", "pptx", "xls", "xlsx", "rtf", "odt"}
IMAGE_EXTS = {"png", "jpg", "jpeg", "gif", "webp", "bmp", "tiff"}
DEFAULT_ALLOWED_EXTS = sorted(DOC_EXTS | IMAGE_EXTS)


# --------------------------------------------------------------------------- #
# Dataclasses
# --------------------------------------------------------------------------- #
@dataclass
class FileAsset:
    """A single downloadable file (pdf/docx/doc/image/...)."""
    url: str
    ext: str = ""
    content_type: str = ""
    is_answer_key: bool = False
    sha256: str = ""
    size: int = 0
    local_path: str = ""
    status: str = ASSET_STATUS_PENDING
    note: str = ""


@dataclass
class ExamPaper:
    """A page that links to one or more exam files."""
    page_url: str
    source_site: str = ""
    title: str = ""
    text_snippet: str = ""
    level: str = SchoolLevel.UNKNOWN.value
    exam_type: str = ExamType.UNKNOWN.value
    year: Optional[int] = None
    subject: str = SUBJECT_ENGLISH
    is_answer_key: bool = False
    discovered_via: str = ""
    assets: list[FileAsset] = field(default_factory=list)
    meta: dict = field(default_factory=dict)


@dataclass
class ExtractResult:
    """What an extractor returns after parsing one fetched page."""
    papers: list[ExamPaper] = field(default_factory=list)
    follow_links: list[str] = field(default_factory=list)


@dataclass
class Classification:
    level: str = SchoolLevel.UNKNOWN.value
    exam_type: str = ExamType.UNKNOWN.value
    year: Optional[int] = None
    is_english: bool = False
    is_answer_key: bool = False
    confidence: float = 0.0


# --------------------------------------------------------------------------- #
# Text / URL helpers
# --------------------------------------------------------------------------- #
_WS = re.compile(r"\s+")
_EXT_RE = re.compile(r"\.([a-z0-9]{1,5})$", re.IGNORECASE)


def now_iso() -> str:
    """UTC timestamp, ISO-8601 e.g. 2026-06-14T09:30:00Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean_text(text: str) -> str:
    return _WS.sub(" ", (text or "")).strip()


def strip_accents(text: str) -> str:
    """Fold Vietnamese diacritics to ASCII for robust keyword matching."""
    nfkd = unicodedata.normalize("NFD", text or "")
    out = "".join(c for c in nfkd if unicodedata.category(c) != "Mn")
    return out.replace("đ", "d").replace("Đ", "D")


def fold(text: str) -> str:
    """Lowercase + accent-stripped + whitespace-collapsed (for matching)."""
    return clean_text(strip_accents((text or "").lower()))


def domain_of(url: str) -> str:
    try:
        netloc = urlparse(url).netloc.lower()
    except Exception:
        return ""
    return netloc[4:] if netloc.startswith("www.") else netloc


def is_http_url(url: str) -> bool:
    return (url or "").lower().startswith(("http://", "https://"))


def normalize_url(url: str, base: Optional[str] = None) -> str:
    """Resolve relative links, drop fragments, normalise scheme/host case."""
    if base:
        url = urljoin(base, url)
    url, _ = urldefrag(url)
    try:
        p = urlparse(url)
    except Exception:
        return url
    if not p.scheme:
        return url
    return urlunparse((p.scheme.lower(), p.netloc, p.path, p.params, p.query, ""))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def safe_slug(text: str, max_len: int = 80) -> str:
    s = slugify(text or "", max_length=max_len, word_boundary=True, separator="-")
    return s or "untitled"


def guess_ext_from_url(url: str) -> str:
    try:
        path = urlparse(url).path
    except Exception:
        return ""
    m = _EXT_RE.search(path)
    return m.group(1).lower() if m else ""


# --------------------------------------------------------------------------- #
# Content sniffing (magic bytes) — shared by the downloader and the QC audit
# --------------------------------------------------------------------------- #
DOC_MAGIC = {
    "pdf": (b"%PDF",),
    "docx": (b"PK\x03\x04",), "xlsx": (b"PK\x03\x04",), "pptx": (b"PK\x03\x04",),
    "odt": (b"PK\x03\x04",), "zip": (b"PK\x03\x04",),
    "doc": (b"\xd0\xcf\x11\xe0",), "xls": (b"\xd0\xcf\x11\xe0",),
    "ppt": (b"\xd0\xcf\x11\xe0",),
    "png": (b"\x89PNG",), "jpg": (b"\xff\xd8\xff",), "jpeg": (b"\xff\xd8\xff",),
    "gif": (b"GIF87a", b"GIF89a"), "webp": (b"RIFF",), "bmp": (b"BM",),
    "rtf": (b"{\\rtf",),
}
_HTML_OPENERS = (b"<!doctype html", b"<html", b"<head", b"<!--", b"<body")


def sniff_content(head: bytes, ext: str) -> tuple[bool, str]:
    """Validate that `head` (a file's leading bytes) matches extension `ext`.

    Returns (ok, note). Catches HTML error pages saved under a document
    extension, empty files, and obvious type mismatches. Unknown extensions
    pass (note "ext-not-checked"). Shared by store.py and verify.py.
    """
    if not head:
        return False, "empty file"
    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n")
    if stripped[:64].lower().startswith(_HTML_OPENERS):
        return False, "looks like HTML (error page?)"
    sigs = DOC_MAGIC.get((ext or "").lower())
    if not sigs:
        return True, "ext-not-checked"
    if head.startswith(sigs):
        return True, ""
    return False, f"bytes don't match .{ext}"


# --------------------------------------------------------------------------- #
# Logging
# --------------------------------------------------------------------------- #
def _force_utf8_streams() -> None:
    """Make stdout/stderr UTF-8 so Vietnamese text never crashes on Windows."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def get_logger(name: str = "crawler", level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        logger.setLevel(level.upper())
        return logger
    _force_utf8_streams()
    if _HAS_RICH:
        from rich.console import Console
        # legacy_windows=False avoids the cp1252 win32 path that mangles
        # Vietnamese; markup=False so brackets in titles/filenames are literal.
        console = Console(stderr=True, legacy_windows=False)
        handler: logging.Handler = RichHandler(
            console=console, rich_tracebacks=True, show_path=False, markup=False
        )
        fmt = "%(message)s"
    else:  # pragma: no cover
        handler = logging.StreamHandler()
        fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    handler.setFormatter(logging.Formatter(fmt, datefmt="%H:%M:%S"))
    logger.addHandler(handler)
    logger.setLevel(level.upper())
    logger.propagate = False
    return logger
