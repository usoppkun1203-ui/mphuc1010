"""Storage layer: download assets to disk + maintain the manifest.

Files are organised as:
    output/<level>/<exam_type>/<year>/<de|dap_an>/<slug>__<hash8>.<ext>

The manifest is an append-only JSONL plus a CSV summary. Both record the
provenance of every saved file so the crawl is resumable and de-duplicated
both by source URL and by content hash.
"""
from __future__ import annotations

import csv
import json
import threading
from pathlib import Path

from .config import AppConfig
from .core import (
    ASSET_STATUS_DOWNLOADED, ASSET_STATUS_DUPLICATE, ASSET_STATUS_FAILED,
    ASSET_STATUS_SKIPPED, ExamPaper, FileAsset, get_logger, guess_ext_from_url,
    now_iso, safe_slug, sha256_bytes, sniff_content,
)
from .net import Fetcher

log = get_logger("crawler.store")

# Map Content-Type -> extension when the URL itself carries none.
_CT_EXT = {
    "application/pdf": "pdf",
    "application/msword": "doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.ms-powerpoint": "ppt",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/vnd.ms-excel": "xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "image/jpeg": "jpg", "image/png": "png", "image/gif": "gif",
    "image/webp": "webp", "application/zip": "zip", "text/rtf": "rtf",
    "application/rtf": "rtf",
}

_MANIFEST_FIELDS = [
    "id", "page_url", "file_url", "local_path", "sha256", "size",
    "content_type", "ext", "title", "level", "exam_type", "year", "subject",
    "is_answer_key", "source_site", "discovered_via", "downloaded_at", "status",
]


class Manifest:
    """Append-only JSONL + CSV summary, with URL/hash de-duplication."""

    def __init__(self, output_dir: str):
        self.dir = Path(output_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.jsonl_path = self.dir / "manifest.jsonl"
        self.csv_path = self.dir / "manifest.csv"
        self._lock = threading.Lock()
        self.seen_urls: set[str] = set()
        self.seen_hashes: set[str] = set()
        self.records: list[dict] = []
        self._load_existing()

    def _load_existing(self):
        if not self.jsonl_path.exists():
            return
        try:
            for line in self.jsonl_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                self.records.append(rec)
                if rec.get("file_url"):
                    self.seen_urls.add(rec["file_url"])
                if rec.get("sha256"):
                    self.seen_hashes.add(rec["sha256"])
            log.info(f"Loaded {len(self.records)} existing manifest records.")
        except Exception as e:
            log.warning(f"Could not read existing manifest: {e}")

    def has_url(self, url: str) -> bool:
        with self._lock:
            return url in self.seen_urls

    def has_hash(self, h: str) -> bool:
        with self._lock:
            return bool(h) and h in self.seen_hashes

    def add(self, record: dict):
        with self._lock:
            self.records.append(record)
            if record.get("file_url"):
                self.seen_urls.add(record["file_url"])
            if record.get("sha256"):
                self.seen_hashes.add(record["sha256"])
            with self.jsonl_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def write_csv(self):
        with self._lock:
            try:
                with self.csv_path.open("w", encoding="utf-8-sig", newline="") as f:
                    w = csv.DictWriter(f, fieldnames=_MANIFEST_FIELDS,
                                       extrasaction="ignore")
                    w.writeheader()
                    for rec in self.records:
                        w.writerow(rec)
            except Exception as e:
                log.warning(f"Could not write CSV manifest: {e}")

    @property
    def count(self) -> int:
        return len(self.records)


class Downloader:
    def __init__(self, cfg: AppConfig, fetcher: Fetcher, manifest: Manifest):
        self.cfg = cfg
        self.fetcher = fetcher
        self.manifest = manifest
        self.max_bytes = int(cfg.download.max_file_mb * 1024 * 1024)
        self.min_image_bytes = int(cfg.download.min_image_kb * 1024)
        self._counter = 0
        self._counter_lock = threading.Lock()

    def _next_id(self) -> str:
        with self._counter_lock:
            self._counter += 1
            return f"f{self._counter:06d}"

    def download_paper_assets(self, paper: ExamPaper) -> int:
        return sum(1 for a in paper.assets if self._download_one(paper, a))

    def _download_one(self, paper: ExamPaper, asset: FileAsset) -> bool:
        if self.manifest.has_url(asset.url):
            asset.status = ASSET_STATUS_SKIPPED
            asset.note = "url-already-in-manifest"
            return False
        if not self.fetcher.allowed(asset.url):
            asset.status = ASSET_STATUS_SKIPPED
            asset.note = "robots-disallow"
            return False

        self.fetcher.limiter.wait(asset.url)
        try:
            data, content_type = self._fetch_bytes(asset.url)
        except Exception as e:
            asset.status = ASSET_STATUS_FAILED
            asset.note = str(e)[:200]
            self._record(paper, asset)
            return False

        asset.size = len(data)
        asset.content_type = content_type
        asset.sha256 = sha256_bytes(data)

        ext = asset.ext or _CT_EXT.get(content_type.split(";")[0].strip().lower(), "")
        asset.ext = ext or guess_ext_from_url(asset.url) or "bin"

        # Reject HTML error/login pages (and empty bodies) before writing — a
        # "Tải về" link that returns HTML must not be saved as a .doc/.pdf.
        ok, note = sniff_content(data[:64], asset.ext)
        if not ok and note.startswith(("looks like HTML", "empty")):
            asset.status = ASSET_STATUS_FAILED
            asset.note = f"rejected: {note}"
            self._record(paper, asset)
            return False

        if asset.ext in ("png", "jpg", "jpeg", "gif", "webp") and \
                asset.size < self.min_image_bytes:
            asset.status = ASSET_STATUS_SKIPPED
            asset.note = "image-too-small"
            return False

        if self.manifest.has_hash(asset.sha256):
            asset.status = ASSET_STATUS_DUPLICATE
            self._record(paper, asset)
            return False

        path = self._build_path(paper, asset)
        if self.cfg.download.skip_existing and path.exists():
            asset.local_path = str(path)
            asset.status = ASSET_STATUS_SKIPPED
            asset.note = "file-exists"
            self._record(paper, asset)
            return False

        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            asset.local_path = str(path)
            asset.status = ASSET_STATUS_DOWNLOADED
        except Exception as e:
            asset.status = ASSET_STATUS_FAILED
            asset.note = str(e)[:200]
            self._record(paper, asset)
            return False

        if self.cfg.download.write_sidecar:
            self._write_sidecar(path, paper, asset)
        self._record(paper, asset)
        log.info(f"saved {path.name}  ({asset.size // 1024} KB)")
        return True

    def _fetch_bytes(self, url: str):
        with self.fetcher.http.stream(url) as resp:
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}")
            ct = resp.headers.get("content-type", "")
            clen = resp.headers.get("content-length")
            if clen and clen.isdigit() and int(clen) > self.max_bytes:
                raise RuntimeError(f"too-large ({clen} bytes)")
            buf = bytearray()
            for chunk in resp.iter_bytes():
                buf.extend(chunk)
                if len(buf) > self.max_bytes:
                    raise RuntimeError("exceeded max size mid-stream")
            return bytes(buf), ct

    def _build_path(self, paper: ExamPaper, asset: FileAsset) -> Path:
        kind = "dap_an" if (asset.is_answer_key or paper.is_answer_key) else "de"
        year = str(paper.year or "nam_khong_ro")
        slug = safe_slug(paper.title or asset.url, 70)
        fname = f"{slug}__{asset.sha256[:8]}.{asset.ext}"
        return (Path(self.cfg.download.output_dir) / paper.level /
                paper.exam_type / year / kind / fname)

    def _write_sidecar(self, path: Path, paper: ExamPaper, asset: FileAsset):
        meta = {
            "page_url": paper.page_url, "file_url": asset.url,
            "title": paper.title, "level": paper.level,
            "exam_type": paper.exam_type, "year": paper.year,
            "subject": paper.subject, "is_answer_key": asset.is_answer_key,
            "source_site": paper.source_site,
            "discovered_via": paper.discovered_via,
            "sha256": asset.sha256, "downloaded_at": now_iso(),
        }
        try:
            Path(str(path) + ".meta.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _record(self, paper: ExamPaper, asset: FileAsset):
        self.manifest.add({
            "id": self._next_id(),
            "page_url": paper.page_url,
            "file_url": asset.url,
            "local_path": asset.local_path,
            "sha256": asset.sha256,
            "size": asset.size,
            "content_type": asset.content_type,
            "ext": asset.ext,
            "title": paper.title,
            "level": paper.level,
            "exam_type": paper.exam_type,
            "year": paper.year,
            "subject": paper.subject,
            "is_answer_key": bool(asset.is_answer_key or paper.is_answer_key),
            "source_site": paper.source_site,
            "discovered_via": paper.discovered_via,
            "downloaded_at": now_iso(),
            "status": asset.status,
        })
